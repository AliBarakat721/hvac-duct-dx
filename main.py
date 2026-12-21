#!/usr/bin/env python3
"""
Duct DX Equipment Selector
==========================
- Analyzes a HAP report (image or PDF)
- Extracts: Total Load, Sensible Load, CFM, ESP, Heating Load
- Requires a documented ESP before equipment selection; also asks for:
  Power Supply, Fan Speed,
  Sound Level, and Design Margins
- Selects suitable models from the Carrier/Miraco equipment database
"""

import csv
import importlib.util
import json
import logging
import math
import re
import shutil
import sqlite3
import sys
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from app_logging import configure_application_logging
from app_meta import application_root, database_path, version_label
from calculation_context import CalculationContext
from catalog_verification import (
    VerificationStatus,
    format_status_tooltip,
    verify_all_catalogs,
)
from equipment_selection import (
    CATALOGS as SELECTION_CATALOGS,
    EquipmentRepository,
    EquipmentSelectionEngine,
    EquipmentSelectionRequest,
    EquipmentSelectionService,
    RequirementStatus,
    load_room_engineering_result,
    requirement_from_room,
    requirement_from_room_engineering,
)

from hap_parser import parse_all_systems, parse_hap_detailed

try:
    from PySide6.QtCore import Qt, QThread, QTimer, Signal
    from PySide6.QtGui import QBrush, QColor
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QDialog,
        QDoubleSpinBox,
        QFileDialog,
        QFormLayout,
        QGridLayout,
        QGroupBox,
        QHBoxLayout,
        QInputDialog,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QSizePolicy,
        QSpinBox,
        QTableWidget,
        QTableWidgetItem,
        QTabWidget,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )
except ImportError as exc:
    raise SystemExit(
        "PySide6 is required to run Duct DX. Install it with: python -m pip install PySide6"
    ) from exc

from hvac_icons import icons

try:
    import pymupdf as fitz
except ImportError:
    fitz = None

import report_builder
import ui_shell
from exporters import FORMATS, export_table
from extractors import pick_extractor
from manual_input import ManualInputDialog
from project_persistence import (
    ProjectFileError,
    create_project_document,
    project_backup_path,
    restore_dependency_state,
    restore_engineering_data,
    restore_p4_state,
    restore_project_components,
    restore_project_relationships,
    restore_room_registry,
    restore_project_state,
    restore_selections,
)
from project_persistence import (
    load_project as read_project_file,
)
from project_persistence import (
    save_project as write_project_file,
)
from report_builder import generate_detailed_report
from room_engineering import import_hap_text
from integration import ProjectRoomService
from integration.dependency_invalidation import (
    default_dependency_graph, graph_for_persistence, invalidate_downstream,
    mark_current,
)
from integration.project_relationships import ProjectRelationshipRegistry
from integration.hap_import_lifecycle import reconcile_hap_import, source_identity
from integration.cad_workspace_dialog import CADWorkspaceDialog


def _cad_diffuser_records(cad_room, positions_m, throw_t50_m,
                          orientations=None):
    """Serialize a placed layout without reassigning surviving diffuser identities."""
    existing = list((cad_room or {}).get("diffusers", []))
    used_existing = set()
    used_tags = {diffuser.get("tag") for diffuser in existing
                 if isinstance(diffuser.get("tag"), str)}
    highest_tag_number = max(
        (int(match.group(1))
         for tag in used_tags
         if (match := re.fullmatch(r"D(\d+)", tag))),
        default=0)
    records = []
    for index, (x_m, y_m) in enumerate(positions_m):
        match_index = next((
            index for index, diffuser in enumerate(existing)
            if index not in used_existing
            and math.dist(
                (float(diffuser.get("x_m", math.inf)),
                 float(diffuser.get("y_m", math.inf))),
                (x_m, y_m)) <= 1e-6
        ), None)
        if match_index is not None:
            old = existing[match_index]
            used_existing.add(match_index)
            tag = old.get("tag")
            diffuser_id = old.get("id") or uuid.uuid4().hex
            if not isinstance(tag, str) or not tag:
                tag = None
        else:
            old = {}
            tag = None
            diffuser_id = uuid.uuid4().hex
        if tag is None:
            while True:
                highest_tag_number += 1
                tag = f"D{highest_tag_number}"
                if tag not in used_tags:
                    break
        used_tags.add(tag)
        orientation = (
            orientations[index] if orientations and index < len(orientations)
            else {})
        records.append({
            "id": diffuser_id,
            "tag": tag,
            "x_m": x_m,
            "y_m": y_m,
            "throw_t50_m": throw_t50_m,
            "pattern": orientation.get("pattern", old.get("pattern", "")),
            "blank_side_deg": orientation.get(
                "blank_side_deg", old.get("blank_side_deg")),
        })
    return records


# ═══════════════════════════════════════════════════════════════
#                         DATABASE SETUP
# ═══════════════════════════════════════════════════════════════

DB = database_path()


# ═══════════════════════════════════════════════════════════════
#                         ESP CALCULATOR
# ═══════════════════════════════════════════════════════════════

FRICTION_PER_METER = 0.015

FITTINGS_PRESSURE = {
    "elbow_90": 0.010,
    "elbow_45": 0.005,
    "tee": 0.015,
    "reducer": 0.008,
    "transition": 0.010,
}

ACCESSORIES_PRESSURE = {
    "filter_standard": 0.08,
    "filter_hepa": 0.25,
    "filter_washable": 0.05,
    "cooling_coil": 0.10,
    "heating_coil": 0.06,
    "damper_manual": 0.02,
    "damper_motorized": 0.05,
    "diffuser": 0.03,
    "grille_return": 0.04,
    "fresh_air_intake": 0.05,
    "vav_box": 0.15,
}

ESP_PRESETS = {
    "Split System (Single Room)": {
        "range": (0.05, 0.12),
        "default": 0.08,
        "desc": "Very short ductwork or no ductwork",
    },
    "Residential - Apartment / Villa": {
        "range": (0.10, 0.18),
        "default": 0.14,
        "desc": "Medium ductwork with a limited number of diffusers",
    },
    "Office / Commercial Shop": {
        "range": (0.15, 0.25),
        "default": 0.20,
        "desc": "Medium ductwork + filter + fresh air",
    },
    "Hotel / Hospital": {
        "range": (0.25, 0.35),
        "default": 0.30,
        "desc": "Long ductwork + high-efficiency filter + fresh air",
    },
    "Mall / Large Building": {
        "range": (0.30, 0.45),
        "default": 0.38,
        "desc": "Long ductwork + VAV + filters",
    },
}


@dataclass
class ESPInput:
    supply_duct_length_m: float = 0.0
    return_duct_length_m: float = 0.0
    elbow_90_count: int = 0
    elbow_45_count: int = 0
    tee_count: int = 0
    reducer_count: int = 0
    transition_count: int = 0
    accessories: list[str] = field(default_factory=list)
    custom_additions: float = 0.0


@dataclass
class ESPResult:
    supply_friction: float = 0.0
    return_friction: float = 0.0
    fittings_total: float = 0.0
    accessories_total: float = 0.0
    custom: float = 0.0
    total: float = 0.0
    breakdown: dict = field(default_factory=dict)


def calculate_esp(data: ESPInput) -> ESPResult:
    result = ESPResult()
    result.supply_friction = data.supply_duct_length_m * FRICTION_PER_METER
    result.return_friction = data.return_duct_length_m * FRICTION_PER_METER
    result.fittings_total = (
        data.elbow_90_count * FITTINGS_PRESSURE["elbow_90"]
        + data.elbow_45_count * FITTINGS_PRESSURE["elbow_45"]
        + data.tee_count * FITTINGS_PRESSURE["tee"]
        + data.reducer_count * FITTINGS_PRESSURE["reducer"]
        + data.transition_count * FITTINGS_PRESSURE["transition"]
    )
    result.accessories_total = sum(
        ACCESSORIES_PRESSURE.get(a, 0.0) for a in data.accessories
    )
    result.custom = data.custom_additions
    result.total = (
        result.supply_friction
        + result.return_friction
        + result.fittings_total
        + result.accessories_total
        + result.custom
    )
    result.breakdown = {
        "Supply Duct Friction": result.supply_friction,
        "Return Duct Friction": result.return_friction,
        "Fittings": result.fittings_total,
        "Accessories": result.accessories_total,
        "Custom": result.custom,
    }
    return result


def suggest_esp_from_cfm(
    cfm: float, app_type: str = "Office / Commercial Shop"
) -> float:
    base = ESP_PRESETS.get(app_type, {}).get("default", 0.20)
    if cfm < 200:
        return base * 0.6
    elif cfm < 400:
        return base * 0.8
    elif cfm < 800:
        return base
    elif cfm < 1500:
        return base * 1.2
    else:
        return base * 1.4


# ═══════════════════════════════════════════════════════════════
#                          ESP DIALOG
# ═══════════════════════════════════════════════════════════════


class ESPDialog(QDialog):
    def __init__(self, parent=None, initial_cfm=0.0):
        super().__init__(parent)
        self.setWindowTitle("ESP Calculator - External Static Pressure")
        self.setMinimumSize(700, 700)
        self.result_esp = None
        self.initial_cfm = initial_cfm
        self.setStyleSheet("""
            QDialog { background: #111827; color: #e5e7eb; }
            QLabel { color: #e5e7eb; }
            QGroupBox {
                border: 1px solid #374151; border-radius: 6px;
                margin-top: 10px; padding: 8px;
                color: #93c5fd; font-weight: bold;
            }
            QGroupBox::title { left: 10px; padding: 0 6px; background: #111827; }
            QPushButton {
                background: #2563eb; color: white; border: 0;
                border-radius: 5px; padding: 8px 14px; font-weight: bold;
            }
            QPushButton:hover { background: #3b82f6; }
            QDoubleSpinBox, QSpinBox, QComboBox {
                background: #1f2937; color: #f9fafb;
                border: 1px solid #4b5563; border-radius: 4px; padding: 6px;
            }
            QTextEdit {
                background: #0b1220; color: #86efac;
                border: 1px solid #374151; border-radius: 4px;
            }
            QTabWidget::pane { border: 1px solid #374151; }
            QTabBar::tab { background: #1f2937; color: #9ca3af; padding: 8px 14px; }
            QTabBar::tab:selected { background: #2563eb; color: white; }
            QCheckBox { color: #e5e7eb; }
        """)
        self.build_ui()
        self.apply_preset()
        self.suggest_from_cfm()

    def build_ui(self):
        root = QVBoxLayout(self)

        title = icons.icon_label("airflow", "External Static Pressure Calculator")
        title.setStyleSheet("font-size: 18px; font-weight: bold; color: #60a5fa;")
        root.setAlignment(title, Qt.AlignCenter)
        root.addWidget(title)

        hint = QLabel(
            "Preliminary estimate only: fixed generic loss constants are not a "
            "traceable pressure-path calculation. Do not use this value as a "
            "documented selection requirement."
        )
        hint.setStyleSheet("color: #9ca3af; font-size: 11px;")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignCenter)
        root.addWidget(hint)

        tabs = QTabWidget()

        # Presets Tab
        tab_preset = QWidget()
        preset_layout = QVBoxLayout(tab_preset)
        preset_group = QGroupBox("Select Application Type")
        preset_group_layout = QVBoxLayout(preset_group)
        self.preset_combo = QComboBox()
        self.preset_combo.addItems(ESP_PRESETS.keys())
        self.preset_combo.currentTextChanged.connect(self.apply_preset)
        preset_group_layout.addWidget(self.preset_combo)
        self.preset_info = QLabel("")
        self.preset_info.setStyleSheet("color: #9ca3af; font-size: 12px;")
        self.preset_info.setWordWrap(True)
        preset_group_layout.addWidget(self.preset_info)
        preset_layout.addWidget(preset_group)
        preset_layout.addStretch()
        tabs.addTab(tab_preset, icons.icon("presets"), "Presets")

        # Detailed Tab
        tab_detail = QWidget()
        detail_layout = QVBoxLayout(tab_detail)

        duct_group = QGroupBox("Ductwork Lengths (meters)")
        duct_layout = QFormLayout(duct_group)
        self.supply_len = QDoubleSpinBox()
        self.supply_len.setRange(0, 100)
        self.supply_len.setSingleStep(0.5)
        self.supply_len.setSuffix(" m")
        duct_layout.addRow("Supply Duct:", self.supply_len)
        self.return_len = QDoubleSpinBox()
        self.return_len.setRange(0, 100)
        self.return_len.setSingleStep(0.5)
        self.return_len.setSuffix(" m")
        duct_layout.addRow("Return Duct:", self.return_len)
        detail_layout.addWidget(duct_group)

        fittings_group = QGroupBox("Fittings")
        fittings_layout = QGridLayout(fittings_group)
        labels = [
            ("Elbow 90°", "elbow90"),
            ("Elbow 45°", "elbow45"),
            ("Tee", "tee"),
            ("Reducer", "reducer"),
            ("Transition", "transition"),
        ]
        for i, (label, attr) in enumerate(labels):
            fittings_layout.addWidget(QLabel(label + ":"), i // 2, (i % 2) * 2)
            spin = QSpinBox()
            spin.setRange(0, 50)
            setattr(self, attr, spin)
            fittings_layout.addWidget(spin, i // 2, (i % 2) * 2 + 1)
        detail_layout.addWidget(fittings_group)

        accessories_group = QGroupBox("Accessories")
        accessories_layout = QVBoxLayout(accessories_group)
        self.acc_checks = {}
        for key, value in ACCESSORIES_PRESSURE.items():
            checkbox = QCheckBox(f"{key.replace('_', ' ').title()} ({value:.2f} in.wg)")
            self.acc_checks[key] = checkbox
            accessories_layout.addWidget(checkbox)
        for key in ["filter_standard", "cooling_coil", "diffuser", "grille_return"]:
            self.acc_checks[key].setChecked(True)
        detail_layout.addWidget(accessories_group)

        custom_group = QGroupBox("Custom Additions")
        custom_layout = QFormLayout(custom_group)
        self.custom = QDoubleSpinBox()
        self.custom.setRange(0, 1.0)
        self.custom.setSingleStep(0.01)
        self.custom.setDecimals(3)
        self.custom.setSuffix(" in.wg")
        custom_layout.addRow("Additional ESP:", self.custom)
        detail_layout.addWidget(custom_group)
        detail_layout.addStretch()
        tabs.addTab(tab_detail, icons.icon("detailed"), "Detailed Calculation")

        root.addWidget(tabs)

        result_group = QGroupBox("Result")
        result_layout = QVBoxLayout(result_group)
        self.result_label = QLabel("Click Calculate")
        self.result_label.setStyleSheet(
            "font-size: 22px; font-weight: bold; color: #34d399; "
            "padding: 12px; background: #0b1220; border-radius: 6px;"
        )
        self.result_label.setAlignment(Qt.AlignCenter)
        result_layout.addWidget(self.result_label)
        self.breakdown_view = QTextEdit()
        self.breakdown_view.setReadOnly(True)
        self.breakdown_view.setMaximumHeight(150)
        result_layout.addWidget(self.breakdown_view)
        root.addWidget(result_group)

        button_row = QHBoxLayout()
        calculate_button = QPushButton("Calculate")
        icons.set_button(calculate_button, "calculate")
        calculate_button.clicked.connect(self.calculate)
        button_row.addWidget(calculate_button)
        self.apply_btn = QPushButton("Apply")
        icons.set_button(self.apply_btn, "apply")
        self.apply_btn.clicked.connect(self.accept)
        self.apply_btn.setEnabled(False)
        button_row.addWidget(self.apply_btn)
        cancel_button = QPushButton("Cancel")
        icons.set_button(cancel_button, "cancel", role="default")
        cancel_button.setStyleSheet("background: #6b7280;")
        cancel_button.clicked.connect(self.reject)
        button_row.addWidget(cancel_button)
        root.addLayout(button_row)

    def apply_preset(self):
        preset = ESP_PRESETS.get(self.preset_combo.currentText(), {})
        if preset:
            self.preset_info.setText(
                f"Recommended range: {preset['range'][0]} - {preset['range'][1]} in.wg\n{preset['desc']}"
            )

    def suggest_from_cfm(self):
        if self.initial_cfm > 0:
            esp = suggest_esp_from_cfm(self.initial_cfm)
            if esp > 0.15:
                self.supply_len.setValue(8.0)
                self.return_len.setValue(4.0)
            elif esp > 0.10:
                self.supply_len.setValue(5.0)
                self.return_len.setValue(3.0)
            else:
                self.supply_len.setValue(3.0)
                self.return_len.setValue(2.0)

    def calculate(self):
        accessories = [k for k, cb in self.acc_checks.items() if cb.isChecked()]
        data = ESPInput(
            supply_duct_length_m=self.supply_len.value(),
            return_duct_length_m=self.return_len.value(),
            elbow_90_count=self.elbow90.value(),
            elbow_45_count=self.elbow45.value(),
            tee_count=self.tee.value(),
            reducer_count=self.reducer.value(),
            transition_count=self.transition.value(),
            accessories=accessories,
            custom_additions=self.custom.value(),
        )
        result = calculate_esp(data)
        self.result_esp = result.total
        self.result_label.setText(f"ESP = {result.total:.3f} in.wg")

        warnings = []
        if result.total > 2.0:
            warnings.append(
                "⚠️ ESP > 2.0 in.wg — very high static pressure! Check duct sizing."
            )
        elif result.total > 0.40:
            warnings.append(
                "ℹ️ ESP > 0.40 in.wg: Exceeds standard split limits; supported by Carrier Rooftops (up to 2.0 in.wg)."
            )
        elif result.total > 0.32:
            warnings.append("⚠️ High ESP — verify selected unit can handle it.")
        elif result.total < 0.05:
            warnings.append("⚠️ ESP is very low — verify the ductwork data.")

        text = "📊 Calculation Breakdown:\n\n"
        for key, value in result.breakdown.items():
            text += f"  • {key:25s}: {value:.3f} in.wg\n"
        text += f"\n  {'─' * 40}\n  {'Total':25s}: {result.total:.3f} in.wg"
        if warnings:
            text += "\n\n" + "\n".join(warnings)
        self.breakdown_view.setPlainText(text)
        self.apply_btn.setEnabled(True)

    def get_esp(self):
        return self.result_esp


class ExtractorWorker(QThread):
    result_ready = Signal(str, dict)
    batch_ready = Signal(str)  # raw text for multi-system reports
    error = Signal(str)
    progress = Signal(int)

    def __init__(self, path, extractor, batch=False):
        super().__init__()
        self.path = path
        self.extractor = extractor
        self.batch = batch

    def run(self):
        try:
            self.progress.emit(20)
            text = self.extractor.extract(self.path)
            self.progress.emit(70)
            if self.batch:
                self.progress.emit(100)
                self.batch_ready.emit(text)
                return
            parsed = parse_hap_detailed(text)
            total, sens, cfm, heat, esp = (
                parsed["total_btu"],
                parsed["sensible_btu"],
                parsed["cfm"],
                parsed["heating_btu"],
                parsed["esp"],
            )
            self.progress.emit(100)
            self.result_ready.emit(
                text,
                {
                    "total_btu": total,
                    "sensible_btu": sens,
                    "cfm": cfm,
                    "heating_btu": heat,
                    "esp": esp,
                    "floor_area": 0,
                    "project_name": "",
                    "warnings": parsed["warnings"],
                    "critical_errors": parsed["critical_errors"],
                },
            )
        except Exception as e:
            logging.getLogger(__name__).exception("Input processing failed")
            self.error.emit(str(e))


class DiffuserLayoutWorker(QThread):
    """Run the CPU-heavy diffuser ranking/placement work off the GUI thread."""

    result_ready = Signal(object)
    error = Signal(str)
    progress = Signal(int)

    def __init__(self, snapshot):
        super().__init__()
        self.snapshot = snapshot

    def run(self):
        try:
            from diffuser_calculator import (
                get_catalog,
                rank_options,
                room_layout_from_geometry,
                select_layout_for_geometry,
            )
            from room_geometry import RoomGeometry

            if self.isInterruptionRequested():
                return
            s = self.snapshot
            geometry = RoomGeometry.from_vertices(s["vertices"], s["height_m"])
            room = room_layout_from_geometry(geometry)
            catalog = get_catalog(s["type_label"])
            self.progress.emit(20)
            ranked = rank_options(
                s["cfm"], application=s["app_key"], catalog=catalog,
                max_nc=s["max_nc"], max_dp_inwg=s["max_dp"], room=room,
                sensible_load_btuh=s["sensible_load_btuh"], top=24)
            if self.isInterruptionRequested():
                return
            layout = select_layout_for_geometry(
                geometry, s["cfm"], application=s["app_key"], catalog=catalog,
                max_nc=s["max_nc"], max_dp_inwg=s["max_dp"],
                sensible_load_btuh=s["sensible_load_btuh"],
                selected_option_index=s["selected_option_index"],
                selected_option_key=s.get("selected_option_key"),
                cancel_check=self.isInterruptionRequested)
            if self.isInterruptionRequested():
                return
            self.progress.emit(100)
            selected_candidate = (
                getattr(layout, "selected_model", None)
                or getattr(layout, "performance", None))
            selected_key = s.get("selected_option_key")
            quantity_model = None
            if selected_key:
                try:
                    model_name, size_label, _ = selected_key.rsplit("|", 2)
                    quantity_model = next(
                        (model for model in catalog
                         if model.model == model_name
                         and model.size_label == size_label),
                        None)
                except ValueError:
                    quantity_model = None
            if quantity_model is None and selected_candidate is not None:
                quantity_model = next(
                    (model for model in catalog
                     if model.model == selected_candidate.model
                     and model.size_label == selected_candidate.size_label),
                    None)
            quantity_option_keys = []
            if quantity_model is not None:
                from diffuser_calculator import option_key
                quantity_options = rank_options(
                    s["cfm"], application=s["app_key"], catalog=[quantity_model],
                    max_nc=s["max_nc"], max_dp_inwg=s["max_dp"], room=room,
                    sensible_load_btuh=s["sensible_load_btuh"], top=24)
                if self.isInterruptionRequested():
                    return
                quantity_option_keys = [
                    option_key(option) for option in quantity_options]
                if selected_key:
                    selected_candidate = next(
                        (option for option in quantity_options
                         if option_key(option) == selected_key),
                        selected_candidate)
            self.result_ready.emit({
                "ranked_candidates": ranked,
                "selected_candidate": selected_candidate,
                "quantity_option_keys": quantity_option_keys,
                "layout": layout,
                # The GUI must verify this before applying the result.  Keeping
                # the signature with the result prevents a fast replacement
                # request from accidentally consuming an older calculation.
                "input_signature": s.get("input_signature"),
            })
        except Exception as exc:
            logging.getLogger(__name__).exception("Diffuser calculation failed")
            self.error.emit(str(exc))


class CatalogVerificationWorker(QThread):
    """Verify catalog provenance without blocking the GUI thread."""

    result_ready = Signal(object)
    error = Signal(str)

    def run(self):
        try:
            self.result_ready.emit(verify_all_catalogs(
                DB, application_root() / "data"))
        except Exception as exc:
            logging.getLogger(__name__).exception(
                "Catalog verification failed")
            self.error.emit(str(exc))


def _search_catalogs_in_worker(db_path, active, request_values, should_stop=None):
    """Run catalog selection with a connection owned by this worker thread."""
    # Searches never write to the catalog. A read-only connection prevents a
    # search from participating in a writer lock held by another startup task.
    connection = sqlite3.connect(
        f"file:{Path(db_path).resolve()}?mode=ro", uri=True, timeout=1.0)
    connection.execute("PRAGMA query_only = ON")
    try:
        engine = EquipmentSelectionEngine(EquipmentRepository(connection))
        rows = []
        warnings = []
        for catalog_label, prefix in active:
            if should_stop is not None and should_stop():
                return None
            try:
                request = EquipmentSelectionRequest(
                    catalog_label=catalog_label,
                    catalog_prefix=prefix,
                    **request_values,
                )
                rows.extend(
                    result.to_legacy_row()
                    for result in engine.select(request))
            except sqlite3.OperationalError as exc:
                warnings.append(f"{catalog_label} catalog unavailable: {exc}")
            if should_stop is not None and should_stop():
                return None
        rows.sort(key=lambda row: (not row[0], row[1]))
        return rows, warnings
    finally:
        connection.close()


class EquipmentSearchWorker(QThread):
    """Perform the potentially expensive equipment search off the GUI thread."""

    result_ready = Signal(object)
    error = Signal(str)

    def __init__(self, snapshot):
        super().__init__()
        self.snapshot = snapshot
        self.started_at = None
        self.finished_at = None

    def run(self):
        self.started_at = time.monotonic()
        logger = logging.getLogger(__name__)
        logger.info("Equipment search worker started generation=%s", self.snapshot["signature"])
        try:
            snapshot = self.snapshot
            result = _search_catalogs_in_worker(
                DB, snapshot["active"], snapshot["request"],
                self.isInterruptionRequested)
            if result is None or self.isInterruptionRequested():
                logger.info(
                    "Equipment search worker interrupted generation=%s", snapshot["signature"])
                return
            rows, warnings = result
            self.result_ready.emit({
                "rows": rows,
                "warnings": warnings,
                "display": snapshot["display"],
                "best_only": snapshot["best_only"],
                "signature": snapshot["signature"],
            })
        except Exception as exc:
            logger.exception(
                "Equipment search failed generation=%s", self.snapshot["signature"])
            self.error.emit(str(exc))
        finally:
            self.finished_at = time.monotonic()
            logger.info(
                "Equipment search worker finished generation=%s duration=%.3fs",
                self.snapshot["signature"], self.finished_at - self.started_at)


class DiffuserCandidateComparisonDialog(QDialog):
    """Compare ranked diffuser candidates without hiding failed screening criteria."""

    HEADERS = (
        "Model", "Size", "Qty", "CFM / ea", "Neck FPM", "ΔP",
        "Acoustics", "Legacy proxy/L", "Table 4", "Screening", "Reason",
    )

    def __init__(self, candidates, selected_key=None, parent=None):
        super().__init__(parent)
        from diffuser_calculator import option_key

        self.candidates = list(candidates or [])
        self.selected_option_key = None
        self.setWindowTitle("Compare Diffuser Candidates")
        self.resize(1180, 560)
        root = QVBoxLayout(self)
        hint = QLabel(
            "Compare catalog and room-screening results. Review candidates marked "
            "Review before accepting a fallback layout.")
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.table = QTableWidget(len(self.candidates), len(self.HEADERS), self)
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setWordWrap(True)
        self.table.setSortingEnabled(False)
        for row, candidate in enumerate(self.candidates):
            warnings = list(getattr(candidate, "warnings", []) or [])
            rationale = getattr(candidate, "rationale", {}) or {}
            nc_limit = getattr(candidate, "max_nc_limit", None)
            if nc_limit is None:
                nc_limit = rationale.get("room_nc_limit")
            nc_value = candidate.nc_estimated
            nc_ok = (
                nc_value is not None
                and (nc_limit is None
                     or nc_value <= float(nc_limit) + 1e-9)
            )
            if nc_value is None:
                warnings.append(
                    "Numeric NC is not published; acoustic compliance cannot be verified.")
            table4_warnings = [
                warning for warning in warnings
                if "Table 4" in warning or warning.startswith("Supply ΔT ")
            ]
            neck_warnings = [
                warning for warning in warnings
                if warning.startswith("Neck velocity ")
            ]
            table4_status = (
                "Review" if table4_warnings else
                ("ΔT n/a" if candidate.delta_t_f is None else "Pass"))
            checks_ok = (
                candidate.adpi_ok and candidate.pressure_ok and nc_ok
                and not table4_warnings and not neck_warnings
                and not rationale.get("violated_rules"))
            band = rationale.get("tl_band") or (0.7, 1.2)
            reason = "; ".join(warnings) if warnings else "No screening warnings."
            values = (
                candidate.model,
                candidate.size_label,
                str(candidate.qty),
                f"{candidate.cfm_per_unit:,.0f}",
                f"{candidate.neck_velocity_fpm:,.0f}",
                f"{candidate.pressure_drop_inwg:.3f} ({'Pass' if candidate.pressure_ok else 'Review'})",
                (f"NC {nc_value:.0f} ({'Pass' if nc_ok else 'Review'})"
                 if nc_value is not None
                 else str(getattr(candidate, "nc_label", None) or "Not published (Review)")),
                (f"{candidate.adpi_ratio_min:.2f}–{candidate.adpi_ratio:.2f} "
                 f"({'Pass' if candidate.adpi_ok else 'Review'}; band {band[0]}–{band[1]})"),
                table4_status,
                "Compliant" if checks_ok else "Review",
                reason,
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setToolTip(str(value))
                self.table.setItem(row, column, cell)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        self.use_button = QPushButton("Use Selected Candidate")
        self.use_button.setEnabled(bool(self.candidates))
        self.use_button.clicked.connect(self._use_selected)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.reject)
        buttons.addStretch()
        buttons.addWidget(self.use_button)
        buttons.addWidget(close_button)
        root.addLayout(buttons)

        if self.candidates:
            selected_row = next(
                (i for i, candidate in enumerate(self.candidates)
                 if option_key(candidate) == selected_key),
                0)
            self.table.selectRow(selected_row)

    def _use_selected(self):
        row = self.table.currentRow()
        if not 0 <= row < len(self.candidates):
            return
        from diffuser_calculator import option_key
        self.selected_option_key = option_key(self.candidates[row])
        self.accept()


# ═══════════════════════════════════════════════════════════════
#                        MAIN APPLICATION
# ═══════════════════════════════════════════════════════════════


def startup_diagnostics():
    """Return human-readable dependency warnings without blocking startup."""
    warnings = []
    for module in ("PySide6", "sqlite3"):
        try:
            if importlib.util.find_spec(module) is None:
                warnings.append(f"Required dependency {module} is unavailable.")
        except (ImportError, ValueError):
            warnings.append(f"Required dependency {module} is unavailable.")

    checks = (
        ("PyVista/VTK 3D room view", ("pyvista", "vtk"), True),
        ("PyMuPDF PDF extraction", ("pymupdf", "fitz"), False),
        ("pytesseract OCR", ("pytesseract",), True),
    )
    for label, modules, require_all in checks:
        states = []
        for module in modules:
            try:
                states.append(importlib.util.find_spec(module) is not None)
            except (ImportError, ValueError):
                states.append(False)
        available = all(states) if require_all else any(states)
        if not available:
            warnings.append(f"{label} is unavailable; related features are disabled.")
    if shutil.which("tesseract") is None:
        warnings.append(
            "Tesseract executable is unavailable; Tesseract OCR cannot run."
        )
    if not DB.is_file():
        warnings.append(f"Equipment database not found: {DB}")
    for warning in warnings:
        logging.getLogger(__name__).warning("Startup diagnostic: %s", warning)
    return warnings


STYLE = """
QWidget{background:#111827;color:#e5e7eb;font-family:Segoe UI;font-size:13px}
QMainWindow{background:#111827}
QGroupBox{border:1px solid #374151;border-radius:6px;margin-top:10px;padding:8px;color:#93c5fd;font-weight:bold}
QGroupBox::title{left:10px;padding:0 6px;background:#111827}
QPushButton{background:#2563eb;color:white;border:0;border-radius:5px;padding:8px 14px;font-weight:bold}
QPushButton:hover{background:#3b82f6}
QPushButton:disabled{background:#374151;color:#6b7280}
QLineEdit,QDoubleSpinBox,QComboBox{background:#1f2937;color:#f9fafb;border:1px solid #4b5563;border-radius:4px;padding:6px}
QTableWidget{background:#0f172a;color:#e5e7eb;gridline-color:#374151}
QHeaderView::section{background:#1f2937;color:#93c5fd;padding:7px;font-weight:bold}
QTextEdit{background:#0b1220;color:#86efac}
QTabWidget::pane{border:1px solid #374151}
QTabBar::tab{background:#1f2937;color:#9ca3af;padding:8px 14px}
QTabBar::tab:selected{background:#2563eb;color:white}
QCheckBox{color:#e5e7eb}
"""


class App(QMainWindow):
    # Display label -> table-name prefix. '' = the original QDMT tables
    # (equipment_model, cooling_performance, ...) built by build_db.py from
    # the QDMT workbook. 'miraco_' = the miraco_* tables built by
    # miraco_loader.py from Carrier_Miraco_HVAC_Selection_Database_v3.xlsx.
    # Compatibility shape retained for the existing UI shell and reports.
    CATALOGS = tuple((spec.label, spec.prefix) for spec in SELECTION_CATALOGS)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "body_splitter"):
            return
        width = self.width()
        if width < 1200 and getattr(self, "_sidebar_visible", False):
            self._sidebar_auto_hidden = True
            ui_shell._set_sidebar_visible(self, False, persist=False)
        elif width >= 1340 and getattr(self, "_sidebar_auto_hidden", False):
            preferred = getattr(self, "_sidebar_preferred_visible", False)
            ui_shell._set_sidebar_visible(self, preferred, persist=False)
            self._sidebar_auto_hidden = False

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{version_label()} - HAP Analyzer")
        self.resize(1500, 900)
        self.setStyleSheet(ui_shell.THEME)

        if not DB.exists():
            message = (
                f"Equipment database was not found:\n\n{DB}\n\n"
                "Build it with `python build_db.py` or set the "
                "HVAC_DX_DATABASE environment variable to a valid database."
            )
            QMessageBox.critical(self, "Database unavailable", message)
            raise RuntimeError(message)

        try:
            self.conn = sqlite3.connect(DB)
        except sqlite3.Error as e:
            message = f"Could not open the equipment database:\n\n{e}"
            QMessageBox.critical(self, "Database error", message)
            raise RuntimeError(message) from e

        self.ocr = None
        # Keep every QThread alive until Qt emits its real QThread.finished
        # signal.  A single ``self.ocr``/``self._diffuser_worker`` reference
        # is not sufficient when a replacement calculation starts first.
        self._active_threads = set()
        self._background_threads = set()
        self._extraction_generation = 0
        self._shutdown_requested = False
        self._shutdown_accepted = False
        self._diffuser_calculation_pending = False
        self._diffuser_request_signature = None
        self._pending_diffuser_request = None
        self._search_worker = None
        self._pending_search_snapshot = None
        self._search_requested_after_extraction = False
        self._search_generation = 0
        self._catalog_verification_worker = None
        self._startup_tasks_started = False
        self.raw = ""
        self.selected_row = -1
        # Fan-speed caching now lives in EquipmentRepository (Phase 1a).
        self.selection_engine = EquipmentSelectionEngine(EquipmentRepository(self.conn))
        # Phase 3: engineering selection controller (Qt-free). It consumes the
        # validated room engineering results and the Phase 1 catalog registry.
        self.selection_service = EquipmentSelectionService(self.conn)
        self._confirmed_selections = {}  # (system_id, room_id) -> ConfirmedSelection
        self._p3_requirement = None
        self._p3_requirement_room_id = None
        self._p3_outcome = None
        self._p3_rows = []
        self._p3_revalidations = {}
        # ── [NEW] Selection Cart ──
        self.cart = {}  # {system_label: {model, catalog, loads...}}
        self._auto_system_n = 0
        self._updating_cart = False
        self._project_path = None
        self._loaded_path = None
        self._project_dirty = False
        self._project_loading = False
        self._project_cad_export_in_progress = False
        self._cad_drawing_sources = {}
        self._cad_drawing_contexts = {}
        self.project_components = {"outdoor_units": []}
        self.project_relationships = ProjectRelationshipRegistry.empty()
        self._unified_dependencies = default_dependency_graph()
        from integration.p4_dependency_coordinator import empty_p4_state
        self._p4_state = empty_p4_state()
        # ── [NEW] Batch systems state ──
        self.systems = []  # list of dicts from parse_all_systems()
        # Additive Phase 2 contract; legacy system dictionaries remain the UI boundary.
        self.room_engineering_result = None
        self._hap_import_lifecycle = {"current": None, "history": []}
        self._current_system_idx = -1
        self._updating_systems = False
        self._esp_is_estimate = False
        self._esp_provenance_status = "MISSING"
        self._esp_value_origin = "MISSING"
        # CAD rooms are owned by the canonical project registry.  The CAD
        # editor remains a capture/mapping surface; diffuser and duct workers
        # consume the persisted canonical IDs and geometry revisions.
        self.project_room_service = ProjectRoomService()
        self.build()
        self.duct_design_page.return_airflow_edit_requested.connect(
            self._on_p4_return_airflow_edit_requested
        )
        self.duct_design_page.return_pressure_edit_requested.connect(
            self._on_p4_return_pressure_edit_requested
        )
        self.duct_design_page.fan_boundary_input.textChanged.connect(
            self._on_fan_boundary_input_changed
        )
        self.duct_design_page.network_recalculation_requested.connect(
            self._on_p4_network_recalculation_requested
        )
        self.duct_design_page.relationship_resolution_requested.connect(
            self._on_p4_relationship_resolution_requested
        )
        self.duct_design_page.relationship_removal_requested.connect(
            self._on_p4_relationship_removal_requested
        )
        self.duct_design_page.return_mapping_requested.connect(
            self._on_p4_return_mapping_requested
        )
        self.duct_design_page.fitting_inputs_edit_requested.connect(
            self._on_p4_fitting_inputs_edit_requested
        )
        self.duct_design_page.airflow_allocation_edit_requested.connect(
            self._on_p4_airflow_allocation_edit_requested
        )
        self.esp.textChanged.connect(self._on_esp_input_changed)
        self.esp_source.textChanged.connect(self._on_esp_source_changed)
        self._refresh_relationship_diagnostics()
        startup_warnings = startup_diagnostics()
        if startup_warnings:
            self.debug.setPlainText(
                "Startup diagnostics:\n" + "\n".join(startup_warnings)
            )
            self.status.setText(
                "Optional components unavailable: " + "; ".join(startup_warnings)
            )
            self.status.setStyleSheet("color: #fbbf24;")

    def showEvent(self, event):
        super().showEvent(event)
        if not self._startup_tasks_started:
            self._startup_tasks_started = True
            # Let Qt finish showing the window before starting both startup
            # jobs; neither job is allowed to block construction or painting.
            QTimer.singleShot(100, self._refresh_catalog_verification_status)
            QTimer.singleShot(100, self.search)

    def build(self):
        ui_shell.build_shell(self)

    def _refresh_catalog_verification_status(self):
        """Display catalog provenance after verification in a worker thread."""
        if not hasattr(self, "catalog_status_indicator"):
            self.catalog_status_indicator = QPushButton("Catalogs: review")
            self.catalog_status_indicator.setObjectName("catalogStatusIndicator")
            self.catalog_status_indicator.setMinimumWidth(0)
            self.catalog_status_indicator.setMaximumWidth(260)
            self.catalog_status_indicator.setSizePolicy(
                QSizePolicy.Maximum, QSizePolicy.Preferred
            )
            self.catalog_status_indicator.setToolTip(
                "Open the Al-Andalosia 2026 source diffuser review table."
            )
            self.catalog_status_indicator.clicked.connect(
                self._show_al_andalosia_2026_review
            )
            self.statusBar().addPermanentWidget(self.catalog_status_indicator)
        if self._catalog_verification_worker is not None:
            return
        self.catalog_status_indicator.setText("Catalogs: verifying…")
        worker = CatalogVerificationWorker()
        self._catalog_verification_worker = worker
        self._track_thread(worker, background=True)
        worker.result_ready.connect(self._on_catalog_verification_done)
        worker.error.connect(self._on_catalog_verification_error)
        worker.start(QThread.LowPriority)

    def _on_catalog_verification_done(self, results):
        matched = sum(
            result.status is VerificationStatus.MATCH for result in results
        )
        total = len(results)
        issues = total - matched
        if not total:
            summary = "Catalogs: no data"
        elif issues:
            summary = f"Catalogs: {matched}/{total} OK · {issues} review"
        else:
            summary = f"Catalogs: {total} verified"

        warning = issues > 0
        self.catalog_status_indicator.setText(summary)
        self.catalog_status_indicator.setToolTip(format_status_tooltip(results))
        self.catalog_status_indicator.setStyleSheet(
            "color: #fbbf24;" if warning else "color: #86efac;")

    def _show_al_andalosia_2026_review(self):
        """Open the read-only source review without enabling selection."""
        try:
            from catalog.al_andalosia_2026_review import create_review_dialog

            dialog = create_review_dialog(self)
            dialog.exec()
        except Exception as exc:
            logging.getLogger(__name__).exception(
                "Could not open Al-Andalosia diffuser review")
            QMessageBox.warning(
                self,
                "Diffuser catalog review unavailable",
                f"The Al-Andalosia 2026 review could not be opened: {exc}",
            )

    def _on_catalog_verification_error(self, message):
        self.catalog_status_indicator.setText("Catalogs: error")
        self.catalog_status_indicator.setToolTip(
            f"Catalog verification could not be completed: {message}")
        self.catalog_status_indicator.setStyleSheet("color: #fbbf24;")

    def _refresh_shell(self):
        ui_shell.refresh_shell(self)

    def _project_settings(self):
        return {
            "diffuser_application": self.diff_app_combo.currentText(),
            "diffuser_type": self.diff_type_combo.currentText(),
            "diffuser_max_nc": float(self.diff_max_nc.value()),
            "diffuser_max_dp_inwg": float(self.diff_max_dp.value()),
            "energy_hours_per_year": int(self.hours_per_year.value()),
            "energy_tariff": self.tariff.text(),
            "energy_currency": self.currency_sym.text(),
            "diffuser_room_width_ft": float(self.diff_width.value()),
            "diffuser_room_length_ft": float(self.diff_length.value()),
            "diffuser_ceiling_height_ft": float(self.diff_height.value()),
        }

    def _project_selection_inputs(self):
        return {
            "total_btu": self.btu.text(),
            "sensible_btu": self.sens.text(),
            "cfm": self.cfm.text(),
            "heating_btu": self.heat.text(),
            "esp": (
                "" if getattr(self, "_esp_is_estimate", False)
                else self.esp.text()
            ),
            "esp_source": (
                "" if getattr(self, "_esp_is_estimate", False)
                else self.esp_source.text() if hasattr(self, "esp_source") else ""
            ),
            "esp_source_kind": (
                "PRELIMINARY" if getattr(self, "_esp_is_estimate", False)
                else getattr(self, "_esp_value_origin", "MISSING")
            ),
            "max_sound": self.max_sound.text(),
            "ceiling_void_mm": self.ceiling_void.text(),
            "ceiling_allowance_mm": self.ceiling_clear.text(),
            "drain_run_m": self.drain_run.text(),
            "catalog_family": self.catalog_family.currentText(),
            "phase": self.phase.currentText(),
            "outdoor_temperature": self.outdoor_temp.currentText(),
            "fan_speed": self.fan_speed.currentText(),
            "ceiling_enforce": self.ceiling_enforce.isChecked(),
            "capacity_margin_percent": float(self.capm.value()),
            "airflow_margin_percent": float(self.afm.value()),
            "sensible_margin_percent": float(self.safm.value()),
            "floor_area_ft2": float(getattr(self, "_current_floor_area", 0.0)),
            "validation_status": getattr(
                self, "_hap_validation_status", "VALID"),
            "validation_warnings": list(
                getattr(self, "_hap_validation_warnings", ())),
            "validation_critical_errors": list(
                getattr(self, "_hap_validation_critical_errors", ())),
            "validation_override_reason": getattr(
                self, "_hap_validation_override_reason", None),
        }

    def _invalidate_project_dependency(self, kind, reason, *, source_value=None):
        """Advance project dependencies and stale affected canonical P4 results."""
        p4_invalidation_applied = False
        room_invalidation_source = None
        room_ids = []
        if kind == "geometry":
            room_invalidation_source = "geometry"
            geometry_records = (
                source_value if isinstance(source_value, list)
                else [source_value] if isinstance(source_value, dict) else []
            )
            room_ids = sorted({
                str(record.get("project_room_id") or "").strip()
                for record in geometry_records
                if isinstance(record, dict) and record.get("project_room_id")
            })
        elif kind == "hap" and isinstance(source_value, dict):
            room_invalidation_source = "hap"
            room_ids = sorted({
                str(room_id).strip()
                for room_id in source_value.get("invalidated_canonical_room_ids", [])
                if room_id
            })
        if room_invalidation_source and room_ids and hasattr(self, "_p4_state"):
            from integration.p4_dependency_coordinator import invalidate_for_room_change

            context = self._equipment_context()
            for room_id in room_ids:
                invalidate_for_room_change(
                    context,
                    self._p4_state,
                    room_id=room_id,
                    source=room_invalidation_source,
                    reason=str(reason),
                )
            self._unified_dependencies = context.unified_dependencies
            p4_invalidation_applied = True
        elif (
            kind == "diffuser"
            and isinstance(source_value, dict)
            and source_value.get("canonical_room_id")
            and hasattr(self, "_p4_state")
        ):
            from integration.p4_dependency_coordinator import invalidate_for_diffuser_change

            context = self._equipment_context()
            invalidate_for_diffuser_change(
                context,
                self._p4_state,
                room_id=str(source_value["canonical_room_id"]),
                reason=str(reason),
                source_value=source_value,
            )
            self._unified_dependencies = context.unified_dependencies
            p4_invalidation_applied = True

        if not p4_invalidation_applied:
            graph = graph_for_persistence(self._unified_dependencies)
            revision = int(graph[kind].get("revision", 0)) + 1
            graph = mark_current(
                graph, kind, revision=revision,
                input_value=source_value, result_value=source_value,
            )
            self._unified_dependencies = invalidate_downstream(
                graph, kind, source_revision=revision, reason=str(reason))

        duct_page = getattr(self, "duct_design_page", None)
        if duct_page is not None and hasattr(duct_page, "set_project_network_state"):
            duct_page.set_project_network_state(self._p4_state, self.project_relationships)
        return self._unified_dependencies

    # ══════════════════════════════════════════════════════════════════
    #  Phase 3 — engineering selection integration
    # ══════════════════════════════════════════════════════════════════
    P3_CANDIDATE_COLUMNS = [
        "Status", "Model", "Manufacturer", "Catalog",
        "Req cap (Btu/h)", "Rated cap", "Δ cap",
        "Req CFM", "Rated CFM", "Δ CFM", "Warnings / rejection",
    ]
    P3_SAVED_COLUMNS = [
        "Room / system", "Model", "Manufacturer", "Catalog",
        "Confirmed status", "Staleness",
    ]

    def _p3_phase2_rooms(self):
        """Official Phase 2 rooms, when the project carries a room result.

        The persisted ``engineering_data.room_engineering`` payload is rebuilt
        through the official ``RoomEngineeringResult`` model, so Phase 3 never
        invents a second room representation.
        """
        payload = getattr(self, "room_engineering_result", None)
        if not payload:
            return ()
        try:
            return tuple(load_room_engineering_result(payload).rooms)
        except (TypeError, ValueError) as exc:
            logging.warning("Phase 2 room engineering payload unusable: %s", exc)
            return ()

    def _p3_room_records(self):
        """Explicit room/system records from the validated HAP results.

        Each record carries stable identifiers, so a confirmed selection is
        always tied to a room/system by ID rather than by table position. When
        the project carries the official Phase 2 room contract those rooms are
        used directly; otherwise the legacy system dictionaries are adapted for
        backward compatibility with projects and imports created before Phase 2.
        """
        records = []
        for room in self._p3_phase2_rooms():
            canonical_room_id = None
            if self.project_room_service.has_rooms:
                for canonical in self.project_room_service.list_all_rooms():
                    relation = self.project_room_service.relationship(canonical.room_id)
                    mapping = (relation.get("source_mappings") or {}).get("hap", {})
                    hap_source_id = str(
                        (room.extraction_metadata or {}).get("hap_source_identity")
                        or room.room_id or ""
                    ).strip()
                    if (mapping.get("status") == "confirmed"
                            and mapping.get("source_id") == hap_source_id):
                        canonical_room_id = canonical.room_id
                        break
            # Once the project has a canonical room registry, an HAP room
            # without an explicitly confirmed source mapping must not enter
            # Equipment Selection under its parser/display ID. That would
            # create a second identity which P4 allocations cannot safely join.
            # Keep the legacy fallback only for projects with no canonical
            # room registry at all.
            if self.project_room_service.has_rooms and not canonical_room_id:
                continue
            records.append({
                "room_id": canonical_room_id or str(room.room_id or "").strip(),
                "hap_room_id": str(room.room_id or "").strip(),
                "room_name": str(room.room_name or "").strip(),
                "system_id": str(room.system_id or "").strip(),
                "application": "duct_split",
                "source": "phase2_room_engineering",
                "phase2_room": room,
                "esp_source_reference": (
                    room.source_report
                    or (
                        (getattr(self, "_hap_import_lifecycle", {}).get("current") or {})
                        .get("source_filename")
                    )
                ),
            })
        if records:
            return [record for record in records if record["room_id"]]
        for system in self.systems:
            name = str(system.get("name") or "").strip()
            if not name:
                continue
            records.append({
                "room_id": name,
                "room_name": name,
                "system_id": name,
                "total_btuh": float(system.get("total_btu") or 0.0),
                "sensible_btuh": float(system.get("sensible_btu") or 0.0),
                "heating_btuh": float(system.get("heating_btu") or 0.0),
                "airflow_cfm": float(system.get("cfm") or 0.0),
                "esp": system.get("esp"),
                "application": "duct_split",
                "source": "hap_room_engineering",
                "phase2_room": None,
                "esp_source_reference": (
                    system.get("esp_source_reference")
                    or (getattr(self, "_hap_import_lifecycle", {}).get("current") or {})
                    .get("source_filename")
                ),
            })
        return records

    def _p3_reset_active_selection(self, message=None):
        """Invalidate candidates whenever the selected room/system changes."""
        self._p3_requirement = None
        self._p3_outcome = None
        self._p3_rows = []
        if hasattr(self, "p3_table"):
            self.p3_table.setRowCount(0)
            self.p3_table.setColumnCount(0)
        if hasattr(self, "p3_detail"):
            self.p3_detail.clear()
        if hasattr(self, "p3_confirm_btn"):
            self.p3_confirm_btn.setEnabled(False)
        if hasattr(self, "p3_search_btn"):
            self.p3_search_btn.setEnabled(False)
        if message and hasattr(self, "p3_requirement"):
            self.p3_requirement.setText(message)

    def _p3_sync_system_combo(self, system_id=None):
        """Keep the Phase 3 room picker aligned with the active HAP system."""
        combo = getattr(self, "p3_system_combo", None)
        if combo is None:
            return False
        records = self._p3_room_records()
        previous_room_id = combo.currentData()
        previous_record = next(
            (item for item in records if item["room_id"] == previous_room_id),
            None,
        )
        if system_id is None and 0 <= self._current_system_idx < len(self.systems):
            system_id = str(self.systems[self._current_system_idx].get("name") or "")
        system_id = str(system_id or "").strip()

        target_index = -1
        if previous_record and (
            not system_id or str(previous_record.get("system_id") or "") == system_id
        ):
            target_index = next(
                (
                    index for index, record in enumerate(records)
                    if record["room_id"] == previous_room_id
                ),
                -1,
            )
        if target_index < 0 and system_id:
            target_index = next(
                (
                    index for index, record in enumerate(records)
                    if str(record.get("system_id") or "").strip() == system_id
                ),
                -1,
            )

        previous_data = combo.currentData()
        self._p3_syncing_system = True
        combo.blockSignals(True)
        try:
            combo.clear()
            for record in records:
                label = record.get("room_name") or record.get("room_id")
                combo.addItem(str(label), record["room_id"])
            # QComboBox selects row zero automatically when items are added.
            # Clear that implicit selection if no room belongs to the active system.
            combo.setCurrentIndex(
                target_index if 0 <= target_index < combo.count() else -1
            )
        finally:
            combo.blockSignals(False)
            self._p3_syncing_system = False
        return previous_data != combo.currentData()

    def _p3_on_system_combo_changed(self, *_):
        """Selecting a Phase 3 room also selects its owning HAP system."""
        if getattr(self, "_p3_syncing_system", False):
            return
        room = self._p3_selected_room()
        if room is None:
            self._p3_reset_active_selection(
                "Select a valid room/system before loading requirements.")
            return
        system_id = str(room.get("system_id") or "").strip()
        system_index = next(
            (
                index for index, system in enumerate(self.systems)
                if str(system.get("name") or "").strip() == system_id
            ),
            -1,
        )
        if system_index < 0:
            self._p3_reset_active_selection(
                f"Selected room belongs to {system_id or 'an unknown system'}, "
                "which is not present in the HAP systems list.")
            return
        if system_index != self._current_system_idx:
            self._p3_reset_active_selection(
                f"Active system changed to {system_id}. Loading its engineering "
                "requirement; previous candidates have been discarded.")
            self._load_system_into_fields(system_index, run_legacy_search=False)
        else:
            self._p3_reset_active_selection(
                "Room/system changed. Loading the selected room requirement.")

        # The room picker is the Phase 3 source of truth. Once its owning
        # system has been synchronized into the legacy input fields, rebuild
        # the requirement for this exact room. This also ensures that a
        # previous room's candidate set can never remain actionable.
        self._p3_load_requirement()

    def _p3_refresh_systems(self):
        if not hasattr(self, "p3_system_combo"):
            return
        system_id = None
        if 0 <= self._current_system_idx < len(self.systems):
            system_id = str(self.systems[self._current_system_idx].get("name") or "")

        # A single legacy system and a single Phase 2 system are an
        # unambiguous one-to-one context even when their display identifiers
        # differ (for example, a legacy HAP label versus a canonical system ID).
        # Do not apply this fallback when multiple legacy systems exist: in
        # that case selecting a different Phase 2 system would be ambiguous.
        records = self._p3_room_records()
        phase2_system_ids = {
            str(record.get("system_id") or "").strip()
            for record in records
            if str(record.get("system_id") or "").strip()
        }
        if (
            len(self.systems) == 1
            and len(phase2_system_ids) == 1
            and system_id not in phase2_system_ids
        ):
            system_id = next(iter(phase2_system_ids))
        self._p3_sync_system_combo(system_id=system_id)

    def _p3_after_project_load(self):
        self._p3_refresh_systems()
        self._p3_requirement = None
        self._p3_requirement_room_id = None
        self._p3_outcome = None
        self._p3_rows = []
        self._p3_revalidations = {}
        if hasattr(self, "p3_table"):
            self.p3_table.setRowCount(0)
            self.p3_table.setColumnCount(0)
        if hasattr(self, "p3_detail"):
            self.p3_detail.setText("")
        if hasattr(self, "p3_confirm_btn"):
            self.p3_confirm_btn.setEnabled(False)
        if hasattr(self, "p3_search_btn"):
            self.p3_search_btn.setEnabled(False)
        if hasattr(self, "p3_detail"):
            self.p3_detail.clear()
        self._p3_render_saved()
        if self._confirmed_selections:
            self._p3_revalidate_all()

    def _p3_clear_requirement_state(self, message=None):
        """Invalidate all candidates whenever their source inputs change."""
        self._p3_requirement = None
        self._p3_requirement_room_id = None
        self._p3_outcome = None
        self._p3_rows = []
        if hasattr(self, "p3_table"):
            self.p3_table.setRowCount(0)
            self.p3_table.setColumnCount(0)
        if hasattr(self, "p3_detail"):
            self.p3_detail.clear()
        if hasattr(self, "p3_confirm_btn"):
            self.p3_confirm_btn.setEnabled(False)
        if hasattr(self, "p3_search_btn"):
            self.p3_search_btn.setEnabled(False)
        if hasattr(self, "p3_requirement") and message:
            self.p3_requirement.setText(message)
        if hasattr(self, "p3_status"):
            self.p3_status.clear()

    def _p3_on_room_changed(self, *_):
        """Load the newly selected room; never leave another room's results visible."""
        if getattr(self, "_project_loading", False):
            return
        self._p3_clear_requirement_state(
            "Room changed. Loading the selected room requirement…")
        if self._p3_selected_room() is not None:
            self._p3_load_requirement()

    def _p3_on_requirement_inputs_changed(self, *_):
        """Invalidate loaded requirements when ESP/application/phase/limits change."""
        if getattr(self, "_project_loading", False):
            return
        self._p3_clear_requirement_state(
            "Engineering inputs changed. Load Requirements again before requesting candidates.")

    def _p3_selected_room(self):
        if not hasattr(self, "p3_system_combo"):
            return None
        room_id = self.p3_system_combo.currentData()
        for record in self._p3_room_records():
            if record["room_id"] == room_id:
                return record
        return None

    def _p3_requirement_for_room(self, room):
        room_esp = room.get("esp")
        try:
            max_sound = float(
                (self.max_sound.text() or "").replace(",", "").strip() or 0)
        except (TypeError, ValueError):
            max_sound = 0.0
        application = (
            self.p3_application.currentText()
            if hasattr(self, "p3_application") else "duct_split")
        phase2_room = room.get("phase2_room")
        if self.project_room_service.has_rooms and phase2_room is None:
            raise ValueError(
                "A unified room registry is present. Legacy system-level requirements cannot bypass canonical room mapping and approval.")
        calculation_context = (
            CalculationContext.canonical(
                self.project_room_service,
                project_key=(str(Path(self._project_path).resolve()) if self._project_path else None),
            )
            if self.project_room_service.has_rooms
            else CalculationContext.legacy()
        )
        if phase2_room is not None and self.project_room_service.has_rooms:
            canonical_id = room.get("room_id")
            if not canonical_id:
                raise ValueError(
                    "This project has a unified room registry. Confirm a HAP-to-canonical room mapping before equipment selection.")
            canonical = self.project_room_service.require_ready_for_calculation(
                canonical_id,
                expected_system_id=str(phase2_room.system_id or ""),
                expected_project_key=(
                    str(Path(self._project_path).resolve())
                    if self._project_path else None),
            )
            if canonical.system_id != str(room.get("system_id") or ""):
                raise ValueError(
                    "The canonical room does not belong to the selected HAP system.")
            from copy import deepcopy
            phase2_room = deepcopy(phase2_room)
            phase2_room.room_id = canonical.room_id
            phase2_room.system_id = canonical.system_id

        if getattr(self, "_esp_is_estimate", False):
            raise ValueError(
                "The calculator ESP is a preliminary estimate; enter a documented "
                "system ESP before equipment selection."
            )
        esp_text_input = self.esp.text().strip()
        esp_value = esp_text_input if esp_text_input else room_esp
        esp_text = str(esp_value or "").replace(",", "").strip()
        if not esp_text:
            raise ValueError(
                "A documented system ESP is required before equipment selection."
            )
        try:
            esp = float(esp_text)
        except (TypeError, ValueError):
            raise ValueError("Enter a numeric system ESP in in.w.g.") from None
        if not math.isfinite(esp) or esp <= 0.001:
            raise ValueError(
                "A positive documented system ESP is required before equipment selection."
            )

        value_origin = getattr(self, "_esp_value_origin", "")
        user_entered = value_origin == "USER_ENTERED"
        esp_source = (
            (self.esp_source.text().strip() if hasattr(self, "esp_source") else "")
            if user_entered
            else (
                room.get("esp_source_reference")
                or (self.esp_source.text().strip() if hasattr(self, "esp_source") else "")
            )
        )
        if not esp_source:
            raise ValueError(
                "A source/reference for the entered ESP is required before equipment selection."
            )
        esp_provenance = {
            "status": (
                "SOURCE_RECORDED"
                if esp_source
                else (
                    "HAP_IMPORTED_SOURCE_NOT_CAPTURED"
                    if room_esp is not None
                    else "USER_ENTERED_SOURCE_NOT_CAPTURED"
                )
            ),
            "value_inwg": esp,
            "source_reference": esp_source or None,
            "source_kind": (
                "USER_ENTERED" if user_entered
                else "HAP_IMPORT" if value_origin == "HAP_IMPORT" or room_esp is not None
                else "UNKNOWN"
            ),
        }
        if phase2_room is not None:
            requirement = requirement_from_room_engineering(
                phase2_room,
                application=application,
                required_esp_inwg=esp if esp > 0 else None,
                max_sound_dba=max_sound if max_sound > 0 else None,
                phase=self.phase.currentText(),
                calculation_context=calculation_context,
            )
        else:
            requirement = requirement_from_room(
                room,
                application=application,
                required_esp_inwg=esp if esp > 0 else None,
                max_sound_dba=max_sound if max_sound > 0 else None,
                phase=self.phase.currentText(),
                calculation_context=calculation_context,
            )
        provenance = dict(requirement.provenance)
        provenance["required_esp"] = esp_provenance
        return replace(requirement, provenance=provenance)

    def _p3_build_requirement(self):
        room = self._p3_selected_room()
        if room is None:
            return None
        return self._p3_requirement_for_room(room)

    def _p3_load_requirement(self):
        if hasattr(self, "p3_detail"):
            self.p3_detail.clear()
        if hasattr(self, "p3_status"):
            self.p3_status.clear()
        try:
            requirement = self._p3_build_requirement()
        except (KeyError, TypeError, ValueError) as exc:
            self._p3_requirement = None
            self._p3_requirement_room_id = None
            self._p3_outcome = None
            self._p3_rows = []
            if hasattr(self, "p3_requirement"):
                self.p3_requirement.setText(f"Calculation gate: {exc}")
            if hasattr(self, "p3_search_btn"):
                self.p3_search_btn.setEnabled(False)
            if hasattr(self, "p3_table"):
                self.p3_table.setRowCount(0)
                self.p3_table.setColumnCount(0)
            if hasattr(self, "p3_confirm_btn"):
                self.p3_confirm_btn.setEnabled(False)
            return
        self._p3_requirement = requirement
        selected_room = self._p3_selected_room()
        self._p3_requirement_room_id = (
            str(selected_room["room_id"]) if requirement is not None and selected_room
            else None
        )
        self._p3_outcome = None
        self._p3_rows = []
        if requirement is None:
            if hasattr(self, "p3_requirement"):
                self.p3_requirement.setText(
                    "No room/system is loaded. Import a HAP report first.")
            if hasattr(self, "p3_search_btn"):
                self.p3_search_btn.setEnabled(False)
            if hasattr(self, "p3_table"):
                self.p3_table.setRowCount(0)
                self.p3_table.setColumnCount(0)
            if hasattr(self, "p3_confirm_btn"):
                self.p3_confirm_btn.setEnabled(False)
            return
        self._p3_render_requirement()
        if hasattr(self, "p3_search_btn"):
            self.p3_search_btn.setEnabled(
                requirement.status is not RequirementStatus.INVALID)
        if hasattr(self, "p3_table"):
            self.p3_table.setRowCount(0)
            self.p3_table.setColumnCount(0)
        if hasattr(self, "p3_confirm_btn"):
            self.p3_confirm_btn.setEnabled(False)

    def _p3_render_requirement(self):
        requirement = self._p3_requirement
        if requirement is None or not hasattr(self, "p3_requirement"):
            return

        def fmt(value, unit=""):
            return "—" if value is None else f"{value:,.0f}{unit}"

        lines = [
            f"<b>{requirement.room_name}</b> · system {requirement.system_id}"
            f" · application {requirement.application}",
            f"Total {fmt(requirement.required_total_capacity_btuh, ' Btu/h')}"
            f" · Sensible {fmt(requirement.required_sensible_capacity_btuh, ' Btu/h')}"
            f" · Heating {fmt(requirement.required_heating_capacity_btuh, ' Btu/h')}"
            f" · Airflow {fmt(requirement.required_airflow_cfm, ' CFM')}",
            f"ESP {fmt(requirement.required_esp_inwg, ' in.wg')}"
            f" · Max sound {fmt(requirement.max_sound_dba, ' dB(A)')}"
            f" · Phase {requirement.phase}",
            f"Status: <b>{requirement.status}</b>"
            f" · policy {requirement.policy_version}",
        ]
        if requirement.issues:
            lines.append("Issues: " + "; ".join(
                f"{issue.field}: {issue.message}" for issue in requirement.issues))
        self.p3_requirement.setText("<br>".join(lines))

    def _p3_search_candidates(self):
        selected_room = self._p3_selected_room()
        selected_room_id = (
            str(selected_room["room_id"]) if selected_room is not None else None
        )
        requirement = self._p3_requirement
        if (requirement is None
                or self._p3_requirement_room_id != selected_room_id):
            self._p3_load_requirement()
            requirement = self._p3_requirement
        if (requirement is None or selected_room_id is None
                or self._p3_requirement_room_id != selected_room_id):
            return
        if requirement.status is RequirementStatus.INVALID:
            self.p3_status.setText(
                "The requirement is invalid; fix the room engineering inputs first.")
            return
        try:
            outcome = self.selection_service.candidates_for(requirement)
        except Exception as exc:  # noqa: BLE001 - surface catalog failures to the user
            logging.getLogger(__name__).exception(
                "Phase 3 candidate search failed")
            self.p3_status.setText(
                f"Candidate search failed: {type(exc).__name__}: {exc}")
            return
        self._p3_outcome = outcome
        self._p3_render_candidates()

    def _p3_render_candidates(self):
        outcome = self._p3_outcome
        if outcome is None or not hasattr(self, "p3_table"):
            return
        evaluations = list(outcome.acceptable) + list(outcome.rejected)
        self._p3_rows = evaluations
        table = self.p3_table
        table.setColumnCount(len(self.P3_CANDIDATE_COLUMNS))
        table.setHorizontalHeaderLabels(self.P3_CANDIDATE_COLUMNS)
        table.setRowCount(len(evaluations))
        for row, evaluation in enumerate(evaluations):
            note = "; ".join(evaluation.warnings)
            if not note:
                note = "; ".join(evaluation.rejection_reasons)
            if not note:
                note = "; ".join(evaluation.missing_fields)
            values = [
                str(evaluation.status),
                evaluation.model,
                evaluation.manufacturer or "—",
                evaluation.catalog_id,
                f"{evaluation.required_total_capacity_btuh:,.0f}",
                "—" if evaluation.catalog_total_capacity_btuh is None
                else f"{evaluation.catalog_total_capacity_btuh:,.0f}",
                "—" if evaluation.total_capacity_difference_btuh is None
                else f"{evaluation.total_capacity_difference_btuh:+,.0f}",
                "—" if evaluation.required_airflow_cfm is None
                else f"{evaluation.required_airflow_cfm:,.0f}",
                "—" if evaluation.catalog_airflow_cfm is None
                else f"{evaluation.catalog_airflow_cfm:,.0f}",
                "—" if evaluation.airflow_difference_cfm is None
                else f"{evaluation.airflow_difference_cfm:+,.0f}",
                note or "—",
            ]
            colour = QColor("#34d399" if evaluation.is_acceptable else "#f87171")
            for column, text in enumerate(values):
                cell = QTableWidgetItem(str(text))
                cell.setForeground(QBrush(colour))
                table.setItem(row, column, cell)
        table.resizeColumnsToContents()
        self.p3_confirm_btn.setEnabled(False)
        if evaluations:
            table.selectRow(0)
            self._p3_on_candidate_selected()
        catalogs = ", ".join(outcome.catalogs_considered) or "none"
        if outcome.acceptable:
            self.p3_status.setText(
                f"{len(outcome.acceptable)} compatible candidate(s), "
                f"{len(outcome.rejected)} rejected. Catalogs considered: {catalogs}.")
        else:
            self.p3_status.setText(
                "No compatible candidate. Review the rejection reasons below. "
                f"Catalogs considered: {catalogs}.")

    def _p3_on_candidate_selected(self):
        selected_room = self._p3_selected_room()
        selected_room_id = (
            str(selected_room["room_id"]) if selected_room is not None else None
        )
        if (self._p3_requirement is None
                or self._p3_requirement_room_id != selected_room_id):
            if hasattr(self, "p3_confirm_btn"):
                self.p3_confirm_btn.setEnabled(False)
            return
        row = self.p3_table.currentRow() if hasattr(self, "p3_table") else -1
        rows = self._p3_rows
        if not (0 <= row < len(rows)):
            if hasattr(self, "p3_confirm_btn"):
                self.p3_confirm_btn.setEnabled(False)
            return
        evaluation = rows[row]
        parts = [
            f"<b>{evaluation.model}</b> — {evaluation.status}",
            f"Ranking score {evaluation.ranking_score:.2f}: "
            f"{evaluation.ranking_explanation}",
        ]
        if evaluation.warnings:
            parts.append("Warnings: " + "; ".join(evaluation.warnings))
        if evaluation.rejection_reasons:
            parts.append("Rejected: " + "; ".join(evaluation.rejection_reasons))
        if evaluation.missing_fields:
            parts.append("Missing catalog data: " + ", ".join(evaluation.missing_fields))
        parts.append(
            f"Provenance: catalog {evaluation.catalog_id} "
            f"v{evaluation.catalog_version}")
        self.p3_detail.setText("<br>".join(parts))
        self.p3_confirm_btn.setEnabled(evaluation.is_acceptable)

    def _on_p4_airflow_allocation_edit_requested(self):
        """Edit explicit confirmed-equipment to approved-room airflow allocations."""
        from duct_design.airflow_allocation_dialog import AirflowAllocationDialog
        from integration.airflow_allocation import (
            AirflowAllocationRecord,
            apply_room_airflow_allocations,
            resolve_room_allocation_records,
        )
        from integration.p4_dependency_coordinator import (
            invalidate_for_airflow_allocation_change,
            set_p4_allocations,
        )

        equipment_options = []
        room_options = []
        from room_engineering.room_adapter import CFM_PER_M3_S
        hap_rooms_by_source = {}
        for hap_room in self._p3_phase2_rooms():
            stable_source_id = str(
                (getattr(hap_room, "extraction_metadata", {}) or {}).get("hap_source_identity")
                or getattr(hap_room, "room_id", "")
            ).strip()
            if stable_source_id:
                hap_rooms_by_source[stable_source_id] = hap_room
        selections = tuple((getattr(self, "_confirmed_selections", {}) or {}).values())
        for selection in selections:
            system_id = str(getattr(selection, "system_id", "") or "")
            equipment_id = str(getattr(selection, "equipment_id", "") or "")
            capacity = getattr(selection, "catalog_airflow_cfm", None)
            if (
                not system_id or not equipment_id
                or getattr(selection, "dependency_status", "CURRENT") != "CURRENT"
                or capacity is None or float(capacity) <= 0
            ):
                continue
            cart_item = self.cart.get(system_id, {})
            indoor_unit_id = cart_item.get("indoor_unit_id")
            if not indoor_unit_id:
                from integration.project_relationships import (
                    RelationshipStatus,
                    RelationshipType,
                )
                room_links = {
                    rel.indoor_unit_id
                    for rel in self.project_relationships.for_room(
                        str(getattr(selection, "room_id", ""))
                    )
                    if (
                        rel.relationship_type is RelationshipType.ROOM_INDOOR_UNIT
                        and rel.status is RelationshipStatus.RESOLVED
                        and rel.indoor_unit_id
                    )
                }
                if len(room_links) == 1:
                    indoor_unit_id = next(iter(room_links))
            equipment_options.append({
                "equipment_id": equipment_id,
                "system_id": system_id,
                "model": getattr(selection, "model", equipment_id),
                "equipment_airflow_cfm": float(capacity),
                "selection_id": getattr(selection, "selection_id", None),
                "indoor_unit_id": indoor_unit_id,
            })
            for room in self.project_room_service.list_rooms(system_id):
                if not self.project_room_service.is_ready_for_calculation(room.room_id):
                    continue
                # Only expose the HAP requirement when it belongs to this exact
                # confirmed room requirement. Missing data is not inferred.
                room_relation = self.project_room_service.relationship(room.room_id)
                hap_mapping = (room_relation.get("source_mappings") or {}).get("hap", {})
                hap_source_id = (
                    str(hap_mapping.get("source_id") or "").strip()
                    if hap_mapping.get("status") == "confirmed" else ""
                )
                hap_room = hap_rooms_by_source.get(hap_source_id)
                hap_airflow = (
                    getattr(getattr(hap_room, "airflow", None), "supply_m3_s", None)
                    if hap_room is not None
                    and str(getattr(hap_room, "system_id", "") or "") == system_id
                    else None
                )
                hap_airflow_valid = bool(
                    hap_airflow is not None
                    and hap_airflow.value is not None
                    and getattr(hap_airflow, "state", None) == "extracted"
                    and str(getattr(hap_airflow, "unit", "")).strip() == "m³/s"
                )
                required = (
                    float(hap_airflow.value) * CFM_PER_M3_S
                    if hap_airflow_valid
                    else None
                )
                room_options.append({
                    "project_room_id": room.room_id,
                    "system_id": system_id,
                    "name": room.name,
                    "required_airflow_cfm": required,
                    "room_source": room.source,
                    "hap_source": hap_source_id or None,
                    "hap_source_report": getattr(hap_room, "source_report", None),
                    "hap_airflow_provenance": (
                        {
                            "present": True,
                            "state": getattr(hap_airflow, "state", None),
                            "unit": getattr(hap_airflow, "unit", None),
                            "source": getattr(hap_airflow, "source", None),
                            "source_section": getattr(hap_airflow, "source_section", None),
                            "source_line": getattr(hap_airflow, "source_line", None),
                            "raw_value": getattr(hap_airflow, "raw_value", None),
                            "raw_unit": getattr(hap_airflow, "raw_unit", None),
                            "normalized_value_m3_s": (
                                float(hap_airflow.value) if hap_airflow_valid else None
                            ),
                            "conversion_factor_to_cfm": (
                                CFM_PER_M3_S if hap_airflow_valid else None
                            ),
                            "validation": "accepted" if hap_airflow_valid else "blocked",
                        }
                        if hap_airflow is not None
                        else {"present": False}
                    ),
                })

        if not equipment_options or not room_options:
            QMessageBox.warning(
                self,
                "Airflow Allocation Unavailable",
                "No current confirmed equipment and approved canonical rooms are "
                "available in the same project system. Confirm equipment and approve "
                "the HAP/CAD room mappings first.",
            )
            return False

        # Hydrate the editor from the canonical Cart allocation records. The
        # P4 list is only a downstream persistence mirror, never the editor's
        # source of truth.
        allocation_systems = sorted({
            str(item.get("system_id") or "")
            for item in equipment_options
            if str(item.get("system_id") or "")
        })
        previous_payload = []
        for allocation_system in allocation_systems:
            resolved = resolve_room_allocation_records(
                self.cart,
                self._p4_state or {},
                allocation_system,
            )
            previous_payload.extend(
                item for item in resolved
                if str(item.get("system_id") or "") == allocation_system
            )

        dialog = AirflowAllocationDialog(
            equipment_options,
            room_options,
            previous_payload,
            self,
        )
        if dialog.exec() != QDialog.Accepted:
            return False

        try:
            allocations = tuple(
                AirflowAllocationRecord.from_dict(item)
                for item in dialog.allocations
            )
            previous = tuple(
                AirflowAllocationRecord.from_dict(item)
                for item in previous_payload
            )
            context = self._equipment_context()
            from integration.project_relationships import (
                RelationshipStatus,
                RelationshipType,
            )
            expected_rooms_by_equipment = {}
            for equipment in equipment_options:
                equipment_id = str(equipment["equipment_id"])
                indoor_unit_id = str(equipment.get("indoor_unit_id") or "")
                if not indoor_unit_id:
                    continue
                served_rooms = {
                    rel.room_id
                    for rel in context.project_relationships.for_indoor_unit(indoor_unit_id)
                    if (
                        rel.relationship_type is RelationshipType.ROOM_INDOOR_UNIT
                        and rel.status is RelationshipStatus.RESOLVED
                        and rel.room_id
                    )
                }
                if served_rooms:
                    expected_rooms_by_equipment[equipment_id] = tuple(sorted(served_rooms))
            apply_room_airflow_allocations(
                context,
                allocations,
                previous_allocations=previous,
                expected_rooms_by_equipment=expected_rooms_by_equipment,
            )
            previous_by_pair = {
                (item.equipment_id, item.project_room_id): item for item in previous
            }
            next_by_pair = {
                (item.equipment_id, item.project_room_id): item for item in allocations
            }
            changed_rooms = {
                item.project_room_id
                for pair, item in next_by_pair.items()
                if (
                    pair not in previous_by_pair
                    or not math.isclose(
                        item.allocated_airflow_cfm,
                        previous_by_pair[pair].allocated_airflow_cfm,
                        rel_tol=0.0,
                        abs_tol=1e-9,
                    )
                    or item.allocation_revision != previous_by_pair[pair].allocation_revision
                )
            }
            changed_rooms.update(
                room_id for equipment_id, room_id in previous_by_pair
                if (equipment_id, room_id) not in next_by_pair
            )
            if changed_rooms:
                invalidate_for_airflow_allocation_change(
                    context,
                    self._p4_state,
                    affected_room_ids=tuple(sorted(changed_rooms)),
                    reason=(
                        "Room airflow allocation changed; recalculate diffuser "
                        "selection and affected Supply/Return networks."
                    ),
                )
            set_p4_allocations(self._p4_state, allocations)
        except (KeyError, TypeError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(
                self, "Airflow Allocation Blocked",
                "The allocation was not saved because engineering validation failed:\\n"
                + str(exc),
            )
            return False

        self._unified_dependencies = context.unified_dependencies
        self.duct_design_page.set_project_network_state(
            self._p4_state, self.project_relationships
        )
        self._mark_project_dirty()
        self._render_cart()
        self._refresh_relationship_diagnostics()
        self.status.setText(
            f"Saved {len(allocations)} validated room airflow allocation(s). "
            "Affected diffuser and duct results are STALE until recalculated."
        )
        return True

    def _equipment_context(self):
        from integration.equipment_cart_integration import ProjectEquipmentContext

        return ProjectEquipmentContext(
            cart=self.cart,
            confirmed_selections=self._confirmed_selections,
            project_components=self.project_components,
            project_relationships=self.project_relationships,
            project_room_service=self.project_room_service,
            unified_dependencies=self._unified_dependencies,
            project_key=(
                str(Path(self._project_path).resolve()) if self._project_path else None
            ),
            cad_drawings=self._current_cad_drawing_contexts(),
        )

    def _integrate_cad_network_into_p4(self, network, mapping, layer_mapping):
        """Promote an accepted CAD network through canonical project P4."""
        from integration.cad_p4_application import (
            CadP4ApplicationError,
            integrate_cad_network_into_p4,
        )

        cad_import = getattr(self.cad_page, "_cad", None)
        identity_builder = getattr(self.cad_page, "_cad_identity", None)
        system_provider = getattr(self.cad_page, "_system_id_provider", None)
        if cad_import is None or not callable(identity_builder):
            message = "CAD → P4 blocked: the accepted CAD drawing context is unavailable."
            self.cad_page.set_p4_integration_status(False, message)
            self.status.setText(message)
            return False
        replace_existing = False
        existing_entry = (self._p4_state.get("networks") or {}).get(
            getattr(network, "network_id", "")
        )
        if isinstance(existing_entry, dict) and isinstance(existing_entry.get("network"), dict):
            from duct_design.orchestrator import to_primitive

            if existing_entry["network"] != to_primitive(network):
                answer = QMessageBox.question(
                    self,
                    "Replace Canonical Duct Network?",
                    f"Network {network.network_id} already exists with different topology. "
                    "Replace its saved topology and recalculate it using the current project "
                    "relationships and engineering inputs?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    message = "CAD → P4 replacement cancelled; existing network was preserved."
                    self.cad_page.set_p4_integration_status(False, message)
                    self.status.setText(message)
                    return False
                replace_existing = True
        try:
            system_id = str(system_provider() or "").strip() if callable(system_provider) else ""
            ctx = self._equipment_context()
            result = integrate_cad_network_into_p4(
                ctx,
                self._p4_state,
                cad_import=cad_import,
                mapping=mapping,
                layer_mapping=layer_mapping,
                network=network,
                identity=identity_builder(),
                system_id=system_id,
                options=self.duct_design_page._options(),
                replace_existing=replace_existing,
            )
        except (CadP4ApplicationError, OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            if (
                isinstance(exc, CadP4ApplicationError)
                and exc.review_registry is not None
                and exc.staged_p4_state is not None
            ):
                from copy import deepcopy
                from integration.p4_dependency_coordinator import invalidate_for_cad_change

                review_context = self._equipment_context()
                previous_dependencies = deepcopy(review_context.unified_dependencies)
                previous_registry = review_context.project_relationships
                previous_room_snapshot = review_context.project_room_service.create_snapshot()
                staged_state = deepcopy(exc.staged_p4_state)
                try:
                    review_context.project_relationships = exc.review_registry
                    invalidate_for_cad_change(
                        review_context,
                        staged_state,
                        affected_cad_handles=exc.affected_cad_handles,
                        affected_room_ids=exc.affected_room_ids,
                        reason=(
                            "CAD mapping or topology changed. Review the stale source relationships "
                            "before recalculating the staged network."
                        ),
                        actor="cad-sync",
                    )
                except (KeyError, TypeError, ValueError, RuntimeError) as stage_error:
                    review_context.unified_dependencies.clear()
                    review_context.unified_dependencies.update(previous_dependencies)
                    review_context.project_relationships = previous_registry
                    review_context.project_room_service.restore_snapshot(previous_room_snapshot)
                    message = f"CAD revision could not be staged for review: {stage_error}"
                    self.cad_page.set_p4_integration_status(False, message)
                    self.status.setText(message)
                    QMessageBox.warning(
                        self, "CAD → P4 Review Staging Failed", self.status.text()
                    )
                    return False

                self.project_relationships = review_context.project_relationships
                self._p4_state = staged_state
                self._unified_dependencies = review_context.unified_dependencies
                self.duct_design_page.set_project_network_state(
                    self._p4_state, self.project_relationships
                )
                self._mark_project_dirty()
                self._refresh_relationship_diagnostics()
                message = (
                    "CAD network revision staged for review. Resolve the stale CAD mappings "
                    "in Project Networks, then recalculate the affected network."
                )
                self.cad_page.set_p4_integration_status(False, message)
                self.status.setText(message)
                return False
            message = f"CAD → P4 integration blocked: {exc}"
            self.cad_page.set_p4_integration_status(False, message)
            self.status.setText(message)
            return False

        self.project_relationships = result.relationships
        self._p4_state = result.p4_state
        self.duct_design_page.set_project_network_state(self._p4_state, self.project_relationships)
        self._mark_project_dirty()
        self._refresh_relationship_diagnostics()
        message = (
            f"CAD → P4 complete: {result.outcome.network_type} network "
            f"{result.outcome.network_id}; "
            f"{len(result.outcome.mapped_room_ids)} room(s); "
            f"input fingerprint {result.outcome.input_fingerprint[:12]}."
        )
        self.cad_page.set_p4_integration_status(True, message)
        self.status.setText(message)
        return True


    def _on_p4_return_airflow_edit_requested(
        self, system_id: str, return_grille_id: str, airflow_cfm: float
    ) -> bool:
        """Apply an explicit return-grille edit through the canonical P4 services."""
        from copy import deepcopy
        from integration.p4_dependency_coordinator import (
            invalidate_for_return_change,
            update_p4_return_terminal_airflow,
        )

        next_state = deepcopy(self._p4_state)
        ctx = self._equipment_context()
        previous_dependencies = deepcopy(ctx.unified_dependencies)
        previous_room_snapshot = ctx.project_room_service.create_snapshot()
        previous_relationships = ctx.project_relationships
        try:
            network_id = update_p4_return_terminal_airflow(
                next_state,
                system_id=system_id,
                return_grille_id=return_grille_id,
                airflow_cfm=airflow_cfm,
            )
            record = next(
                item for item in next_state.get("return_terminals", [])
                if isinstance(item, dict)
                and str(item.get("system_id") or "") == str(system_id)
                and str(item.get("return_grille_id") or "") == str(return_grille_id)
            )
            room_id = str(record.get("project_room_id") or "").strip()
            if not room_id:
                raise ValueError(
                    "The selected return grille has no canonical room mapping."
                )
            reason = (
                f"Return airflow for grille {return_grille_id!r} changed to "
                f"{float(airflow_cfm):g} CFM; recalculate its RETURN network."
            )
            invalidate_for_return_change(
                ctx,
                next_state,
                room_id=room_id,
                reason=reason,
                network_ids=(network_id,),
                source_value={
                    "system_id": str(system_id),
                    "return_grille_id": str(return_grille_id),
                    "airflow_cfm": float(airflow_cfm),
                },
            )
        except (StopIteration, KeyError, TypeError, ValueError, RuntimeError) as exc:
            ctx.unified_dependencies.clear()
            ctx.unified_dependencies.update(previous_dependencies)
            ctx.project_relationships = previous_relationships
            ctx.project_room_service.restore_snapshot(previous_room_snapshot)
            self.status.setText(f"Return airflow update blocked: {exc}")
            QMessageBox.warning(self, "Return Airflow Update Blocked", str(exc))
            return False

        self._p4_state = next_state
        self._unified_dependencies = ctx.unified_dependencies
        self.duct_design_page.set_project_network_state(self._p4_state, self.project_relationships)
        self._mark_project_dirty()
        self.status.setText(
            f"Return grille {return_grille_id} updated to {float(airflow_cfm):g} CFM. "
            f"Network {network_id} is STALE; recalculate before relying on its results."
        )
        return True

    def _on_p4_return_pressure_edit_requested(
        self,
        system_id: str,
        return_grille_id: str,
        pressure_loss_inwg: float,
        data_source: str,
        source_reference: str,
        source_revision: str,
    ) -> bool:
        """Persist explicit return-grille pressure evidence and invalidate dependent results."""
        from copy import deepcopy
        from integration.p4_dependency_coordinator import (
            invalidate_for_return_change,
            update_p4_return_terminal_pressure_loss,
        )

        next_state = deepcopy(self._p4_state)
        ctx = self._equipment_context()
        previous_dependencies = deepcopy(ctx.unified_dependencies)
        previous_room_snapshot = ctx.project_room_service.create_snapshot()
        previous_relationships = ctx.project_relationships
        try:
            network_id = update_p4_return_terminal_pressure_loss(
                next_state,
                system_id=system_id,
                return_grille_id=return_grille_id,
                pressure_loss_inwg=pressure_loss_inwg,
                data_source=data_source,
                source_reference=source_reference,
                source_revision=source_revision,
            )
            record = next(
                item for item in next_state.get("return_terminals", [])
                if isinstance(item, dict)
                and str(item.get("system_id") or "") == str(system_id)
                and str(item.get("return_grille_id") or "") == str(return_grille_id)
            )
            room_id = str(record.get("project_room_id") or "").strip()
            if not room_id:
                raise ValueError("The selected return grille has no canonical room mapping.")
            reason = (
                f"Return pressure loss for grille {return_grille_id!r} changed to "
                f"{float(pressure_loss_inwg):g} in.w.g.; recalculate its RETURN network."
            )
            invalidate_for_return_change(
                ctx,
                next_state,
                room_id=room_id,
                reason=reason,
                network_ids=(network_id,),
                source_value={
                    "system_id": str(system_id),
                    "return_grille_id": str(return_grille_id),
                    "pressure_loss_inwg": float(pressure_loss_inwg),
                    "data_source": str(data_source),
                    "source_reference": str(source_reference),
                    "source_revision": str(source_revision),
                },
            )
        except (StopIteration, KeyError, TypeError, ValueError, RuntimeError) as exc:
            ctx.unified_dependencies.clear()
            ctx.unified_dependencies.update(previous_dependencies)
            ctx.project_relationships = previous_relationships
            ctx.project_room_service.restore_snapshot(previous_room_snapshot)
            self.status.setText(f"Return pressure update blocked: {exc}")
            QMessageBox.warning(self, "Return Pressure Update Blocked", str(exc))
            return False

        self._p4_state = next_state
        self._unified_dependencies = ctx.unified_dependencies
        self.duct_design_page.set_project_network_state(self._p4_state, self.project_relationships)
        self._mark_project_dirty()
        self.status.setText(
            f"Return grille {return_grille_id} pressure loss updated to "
            f"{float(pressure_loss_inwg):g} in.w.g. ({data_source}; {source_reference}; "
            f"{source_revision}). Network {network_id} and system fan budget are STALE."
        )
        return True


    def _on_fan_boundary_input_changed(self) -> None:
        """Invalidate fan-pressure results separately from duct-network results.

        Only air-density changes affect the network's fitting-loss calculation;
        fan planes, velocities, inventory and equipment contributions affect the
        fan pressure result and complete system budget.
        """
        from copy import deepcopy
        from duct_design.orchestrator import FanBoundaryInput, to_primitive

        state = deepcopy(self._p4_state)
        networks = state.get("networks")
        if not isinstance(networks, dict) or not networks:
            return
        try:
            current_boundary = to_primitive(self.duct_design_page.fan_boundary_model())
            invalid_input = False
        except (ValueError, TypeError, KeyError):
            current_boundary = None
            invalid_input = True
        default_boundary = to_primitive(FanBoundaryInput())
        effective_current_boundary = (
            current_boundary if isinstance(current_boundary, dict) else default_boundary
        )
        affected_systems = set()
        changed = False
        for entry in networks.values():
            if not isinstance(entry, dict):
                continue
            snapshot = entry.get("result_snapshot")
            provenance = snapshot.get("provenance") if isinstance(snapshot, dict) else None
            inputs = provenance.get("calculation_inputs") if isinstance(provenance, dict) else None
            saved_boundary = inputs.get("fan_boundary") if isinstance(inputs, dict) else None
            # The untouched editor represents the same default boundary
            # that the orchestrator uses internally. Do not mark that
            # default-only snapshot stale merely because the UI exposes it as
            # None (meaning "no explicit boundary supplied").
            default_only_unchanged = (
                current_boundary is None and saved_boundary == default_boundary
            )
            if invalid_input or (saved_boundary != current_boundary and not default_only_unchanged):
                if isinstance(snapshot, dict):
                    # Fan-plane references, velocities, inventory and equipment
                    # contributions affect the fan calculation, not duct sizing
                    # or the Supply/Return critical path. Keep network freshness
                    # independent and track the fan sub-result explicitly.
                    snapshot["fan_result_dependency_status"] = "STALE"
                    snapshot["fan_result_stale_reason"] = (
                        "Fan boundary inputs changed or are invalid; recalculate "
                        "the fan pressure result and complete system fan budget."
                    )
                    saved_density = (
                        saved_boundary.get("air_density_kg_m3")
                        if isinstance(saved_boundary, dict) else None
                    )
                    saved_density_unit = (
                        saved_boundary.get("air_density_unit", "kg/m3")
                        if isinstance(saved_boundary, dict) else None
                    )
                    current_density = effective_current_boundary.get("air_density_kg_m3")
                    current_density_unit = effective_current_boundary.get(
                        "air_density_unit", "kg/m3"
                    )
                    try:
                        from duct_design.air_density import validate_air_density
                        density_changed = invalid_input or saved_density is None or current_density is None
                        if not density_changed:
                            density_changed = not math.isclose(
                                validate_air_density(saved_density, saved_density_unit),
                                validate_air_density(current_density, current_density_unit),
                                rel_tol=1e-9,
                                abs_tol=1e-12,
                            )
                    except (TypeError, ValueError):
                        density_changed = True
                    if density_changed:
                        snapshot["dependency_status"] = "STALE"
                        snapshot["stale_reason"] = (
                            "Fan-boundary air density changed or is invalid; recalculate "
                            "the affected duct network and system fan budget."
                        )
                system_id = str(entry.get("system_id") or "").strip()
                if system_id:
                    affected_systems.add(system_id)
                changed = True
        budgets = state.get("system_fan_budgets")
        if isinstance(budgets, dict):
            for system_id in affected_systems:
                budget = budgets.get(system_id)
                if isinstance(budget, dict):
                    budget["dependency_status"] = "STALE"
                    budget["stale_reason"] = "Shared fan boundary inputs changed."
        if changed:
            self._p4_state = state
            self.duct_design_page.set_project_network_state(
                self._p4_state, self.project_relationships
            )
            self._mark_project_dirty()
            self.status.setText(
                "Fan boundary inputs changed. Fan pressure results and system fan budgets "
                "are STALE; duct sizing remains current unless air density changed."
            )

    def _on_p4_network_recalculation_requested(self, network_id: str) -> bool:
        """Recalculate a persisted canonical network using the P4 orchestrator."""
        from integration.cad_p4_application import (
            CadP4ApplicationError,
            recalculate_p4_network,
            recalculate_p4_system,
        )

        ctx = self._equipment_context()
        try:
            fan_boundary = self.duct_design_page.fan_boundary_model()
            system_result = recalculate_p4_system(
                ctx,
                self._p4_state,
                network_id=network_id,
                fan_boundary=fan_boundary,
                cad_drawings=self._current_cad_drawing_contexts(),
            )
            result = system_result or recalculate_p4_network(
                ctx,
                self._p4_state,
                network_id=network_id,
                fan_boundary=fan_boundary,
                cad_drawings=self._current_cad_drawing_contexts(),
            )
        except (CadP4ApplicationError, OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            self.status.setText(f"P4 network recalculation blocked: {exc}")
            QMessageBox.warning(self, "Network Recalculation Blocked", str(exc))
            return False

        self.project_relationships = result.relationships
        self._unified_dependencies = ctx.unified_dependencies
        self._p4_state = result.p4_state
        self.duct_design_page.set_project_network_state(self._p4_state, self.project_relationships)
        self._mark_project_dirty()
        self._refresh_relationship_diagnostics()
        if system_result is not None:
            fan = system_result.fan_result
            self.status.setText(
                f"System {system_result.system_id} recalculated from Supply "
                f"{system_result.supply_network_id} and Return {system_result.return_network_id}. "
                f"Supply loss: {fan.supply_pressure_loss_inwg} in.w.g.; "
                f"Return loss: {fan.return_pressure_loss_inwg} in.w.g.; "
                f"Equipment loss: {fan.equipment_pressure_loss_inwg} in.w.g.; "
                f"Fan total: {fan.fan_total_pressure_inwg} in.w.g.; "
                f"FESP: {fan.fan_external_static_pressure_inwg} in.w.g. "
                f"({fan.status.value}; modeled, not certified)."
            )
        else:
            self.status.setText(
                f"Canonical network {network_id} recalculated. "
                f"Dependency status: {result.outcome.dependency_status}. "
                "Add the matching Supply or Return network to compose the complete system fan budget."
            )
        return True



    def _on_p4_fitting_inputs_edit_requested(
        self, network_id: str, fittings: tuple
    ) -> bool:
        """Persist typed fitting inputs by recalculating the canonical P4 network."""
        from duct_design.fitting.models import FittingInput
        from integration.cad_p4_application import (
            CadP4ApplicationError,
            recalculate_p4_network,
        )

        selected = tuple(fittings or ())
        if any(not isinstance(item, FittingInput) for item in selected):
            message = "Fitting update contains an invalid typed FittingInput record."
            self.status.setText(message)
            QMessageBox.warning(self, "Fitting Update Blocked", message)
            return False
        if any(
            not isinstance(item.fitting_id, str) or not item.fitting_id.strip()
            or not isinstance(item.segment_id, str) or not item.segment_id.strip()
            for item in selected
        ):
            message = "Every fitting requires a non-empty fitting ID and segment ID."
            self.status.setText(message)
            QMessageBox.warning(self, "Fitting Update Blocked", message)
            return False
        fitting_ids = [item.fitting_id for item in selected]
        if len(fitting_ids) != len(set(fitting_ids)):
            message = "Fitting IDs must be unique within the selected network."
            self.status.setText(message)
            QMessageBox.warning(self, "Fitting Update Blocked", message)
            return False

        ctx = self._equipment_context()
        try:
            result = recalculate_p4_network(
                ctx,
                self._p4_state,
                network_id=str(network_id),
                fittings=selected,
                # An empty live-editor list does not mean the project has no
                # persisted CAD drawing context. Fall back to ctx.cad_drawings.
                cad_drawings=self._current_cad_drawing_contexts() or None,
            )
        except (CadP4ApplicationError, OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            self.status.setText(f"P4 fitting update blocked: {exc}")
            QMessageBox.warning(self, "Fitting Update Blocked", str(exc))
            return False

        self.project_relationships = result.relationships
        self._unified_dependencies = ctx.unified_dependencies
        self._p4_state = result.p4_state
        self.duct_design_page.set_project_network_state(
            self._p4_state, self.project_relationships
        )
        self._mark_project_dirty()
        self._refresh_relationship_diagnostics()
        self.status.setText(
            f"Saved {len(selected)} typed fitting input(s) and recalculated "
            f"network {network_id}. Review coefficient applicability and fan-pressure "
            "evidence before design release."
        )
        return True


    def _on_p6_fitting_package_apply_requested(self, network_id: str, package) -> bool:
        """Apply a complete routed ASHRAE fitting set through canonical P4 recalculation."""
        from integration.cad_p4_application import CadP4ApplicationError, recalculate_p4_network

        try:
            # Validate completeness before touching project state; this rejects partial
            # schedules and unresolved tee/transition entries for the selected network.
            fitting_inputs = package.fitting_inputs_for_network(str(network_id))
            if not fitting_inputs:
                raise ValueError("The selected network has no resolved routed fitting inputs.")
            entry = (self._p4_state.get("networks") or {}).get(str(network_id), {})
            snapshot = entry.get("result_snapshot") if isinstance(entry, dict) else None
            provenance = snapshot.get("provenance") if isinstance(snapshot, dict) else None
            calculation_inputs = provenance.get("calculation_inputs") if isinstance(provenance, dict) else None
            saved_fittings = calculation_inputs.get("fittings", ()) if isinstance(calculation_inputs, dict) else ()
            if saved_fittings:
                answer = QMessageBox.question(
                    self,
                    "Replace Existing Fitting Inputs?",
                    f"Network {network_id} already has {len(saved_fittings)} saved typed fitting input(s). "
                    f"Applying the routed ASHRAE package will replace that complete set with "
                    f"{len(fitting_inputs)} routed fitting input(s). Continue?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    message = "Routed fitting application cancelled; existing P4 fitting inputs were preserved."
                    self.status.setText(message)
                    self.cad_page.p6_status.setText(message)
                    return False
            ctx = self._equipment_context()
            result = recalculate_p4_network(
                ctx,
                self._p4_state,
                network_id=str(network_id),
                fittings=(),
                routed_cad_package=package,
                cad_drawings=self._current_cad_drawing_contexts() or None,
            )
        except (CadP4ApplicationError, OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            message = f"P4 fitting application blocked for {network_id}: {exc}"
            self.status.setText(message)
            self.cad_page.set_p6_fitting_apply_status(False, message)
            QMessageBox.warning(self, "ASHRAE Fitting Application Blocked", str(exc))
            return False

        self.project_relationships = result.relationships
        self._unified_dependencies = ctx.unified_dependencies
        self._p4_state = result.p4_state
        self.duct_design_page.set_project_network_state(self._p4_state, self.project_relationships)
        self._mark_project_dirty()
        self._refresh_relationship_diagnostics()
        message = (
            f"Applied {len(fitting_inputs)} routed ASHRAE fitting input(s) and recalculated "
            f"canonical P4 network {network_id}. Results remain provisional; review ESP, "
            "critical path, coefficient applicability, and source provenance before release."
        )
        self.status.setText(message)
        self.cad_page.set_p6_fitting_apply_status(True, message)
        return True

    def _on_p4_return_mapping_requested(
        self,
        system_id: str,
        return_grille_id: str,
        network_id: str,
        terminal_id: str,
    ) -> bool:
        """Create an explicit RETURN terminal mapping and invalidate prior results atomically."""
        from copy import deepcopy
        from dataclasses import replace
        from duct_design.network import NetworkType
        from duct_design.orchestrator import network_from_mapping
        from integration.duct_network_integration import (
            DuctNetworkIntegrationError,
            ReturnAirTerminalRecord,
            map_terminal_to_network,
        )
        from integration.p4_dependency_coordinator import invalidate_for_return_change
        from integration.project_relationships import AirTerminalKind
        from integration.referential_integrity import validate_project_relationships

        next_state = deepcopy(self._p4_state)
        ctx = self._equipment_context()
        previous_dependencies = deepcopy(ctx.unified_dependencies)
        previous_room_snapshot = ctx.project_room_service.create_snapshot()
        previous_relationships = ctx.project_relationships
        try:
            records = next_state.get("return_terminals")
            if not isinstance(records, list):
                raise ValueError("P4 return terminal records are unavailable.")
            matches = [
                (index, row) for index, row in enumerate(records)
                if isinstance(row, dict)
                and str(row.get("system_id") or "") == str(system_id)
                and str(row.get("return_grille_id") or "") == str(return_grille_id)
            ]
            if len(matches) != 1:
                raise ValueError(
                    f"Expected one return record for {system_id!r}/{return_grille_id!r}; "
                    f"found {len(matches)}."
                )
            index, raw_record = matches[0]
            record = ReturnAirTerminalRecord.from_dict(raw_record)
            if (
                record.network_id
                and str(record.network_id) != str(network_id)
            ) or (
                record.terminal_id
                and str(record.terminal_id) != str(terminal_id)
            ):
                raise ValueError(
                    "The requested mapping conflicts with an existing partial return mapping. "
                    "Resolve the existing relationship before replacing it."
                )
            if (
                record.network_id == str(network_id)
                and record.terminal_id == str(terminal_id)
            ):
                raise ValueError("This return grille is already mapped to the selected terminal.")

            networks = next_state.get("networks")
            entry = networks.get(str(network_id)) if isinstance(networks, dict) else None
            if not isinstance(entry, dict) or not isinstance(entry.get("network"), dict):
                raise ValueError(f"Canonical network {network_id!r} is unavailable.")
            if str(entry.get("system_id") or "") != str(system_id):
                raise ValueError("The selected RETURN network belongs to a different system.")
            network = network_from_mapping(entry["network"])
            if network.network_type is not NetworkType.RETURN:
                raise ValueError("Return grilles can only be mapped to a RETURN network.")
            terminal = next(
                (item for item in network.terminals if item.terminal_id == str(terminal_id)),
                None,
            )
            if terminal is None:
                raise ValueError(f"Return terminal {terminal_id!r} is not in the selected network.")
            if terminal.room_id != record.project_room_id:
                raise ValueError(
                    "The selected network terminal does not have the same canonical room ID "
                    "as this return grille."
                )
            if abs(float(terminal.required_airflow_cfm) - record.return_airflow_cfm) > 1.0:
                raise ValueError(
                    "The selected terminal airflow does not match the explicit return-grille "
                    "airflow. Update the design inputs; no automatic balancing is applied."
                )
            for other in records:
                if (
                    isinstance(other, dict)
                    and other is not raw_record
                    and str(other.get("network_id") or "") == str(network_id)
                    and str(other.get("terminal_id") or "") == str(terminal_id)
                ):
                    raise ValueError("The selected network terminal is already mapped to another grille.")

            map_terminal_to_network(
                ctx,
                air_terminal_id=str(return_grille_id),
                air_terminal_kind=AirTerminalKind.RETURN_GRILLE,
                project_room_id=record.project_room_id,
                system_id=str(system_id),
                terminal_id=str(terminal_id),
                network=network,
                actor="user",
                reason="User explicitly mapped a return grille to a canonical RETURN terminal.",
            )
            updated = replace(
                record,
                network_id=str(network_id),
                terminal_id=str(terminal_id),
                provenance={
                    **dict(record.provenance),
                    "mapping_source": "user_explicit",
                    "mapping_reason": "User selected the canonical RETURN network and terminal.",
                },
            )
            records[index] = updated.to_dict()
            reason = (
                f"Return grille {return_grille_id!r} was explicitly mapped to "
                f"{network_id}/{terminal_id}; recalculate the RETURN network."
            )
            invalidate_for_return_change(
                ctx,
                next_state,
                room_id=record.project_room_id,
                reason=reason,
                network_ids=(str(network_id),),
                source_value={
                    "system_id": str(system_id),
                    "return_grille_id": str(return_grille_id),
                    "network_id": str(network_id),
                    "terminal_id": str(terminal_id),
                },
            )
            validation_context = self._relationship_validation_context()
            validation_context["relationships"] = ctx.project_relationships
            new_ids = tuple(
                rel.relationship_id
                for rel in ctx.project_relationships.relationships
                if previous_relationships.get(rel.relationship_id) is None
            )
            validation_context["relationship_ids"] = new_ids
            report = validate_project_relationships(**validation_context)
            if not report.is_valid:
                raise DuctNetworkIntegrationError(
                    "Return mapping failed project relationship validation: "
                    + "; ".join(item.message for item in report.errors)
                )
        except (
            DuctNetworkIntegrationError, StopIteration, KeyError, TypeError,
            ValueError, RuntimeError,
        ) as exc:
            ctx.unified_dependencies.clear()
            ctx.unified_dependencies.update(previous_dependencies)
            ctx.project_relationships = previous_relationships
            ctx.project_room_service.restore_snapshot(previous_room_snapshot)
            self.status.setText(f"Return mapping blocked: {exc}")
            QMessageBox.warning(self, "Return Mapping Blocked", str(exc))
            return False

        self.project_relationships = ctx.project_relationships
        self._p4_state = next_state
        self._unified_dependencies = ctx.unified_dependencies
        self.duct_design_page.set_project_network_state(
            self._p4_state, self.project_relationships
        )
        self._mark_project_dirty()
        self._refresh_relationship_diagnostics()
        self.status.setText(
            f"Return grille {return_grille_id} mapped to {network_id}/{terminal_id}. "
            "The RETURN network is STALE and must be recalculated."
        )
        return True


    def _on_p4_relationship_removal_requested(self, relationship_id: str) -> bool:
        """Remove only a stale CAD ROOM_TERMINAL link whose source entity is gone."""
        from copy import deepcopy
        from integration.p4_dependency_coordinator import invalidate_for_network_change
        from integration.project_relationships import (
            AirTerminalKind,
            RelationshipContractError,
            RelationshipStatus,
            RelationshipType,
        )

        relationship = self.project_relationships.get(str(relationship_id))
        if relationship is None:
            self.status.setText("CAD relationship removal blocked: relationship no longer exists.")
            return False
        if (
            relationship.status is not RelationshipStatus.STALE
            or "source_entity_missing_from_revision" not in relationship.stale_reasons
            or relationship.relationship_type is not RelationshipType.ROOM_TERMINAL
            or not relationship.terminal_id
        ):
            self.status.setText(
                "Only a stale ROOM_TERMINAL relationship with a missing CAD source can be removed."
            )
            return False
        answer = QMessageBox.question(
            self,
            "Remove Missing CAD Mapping?",
            f"Remove the missing CAD mapping for terminal {relationship.terminal_id}? "
            "The affected network will become STALE and must be remapped before recalculation.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return False

        next_state = deepcopy(self._p4_state)
        ctx = self._equipment_context()
        previous_dependencies = deepcopy(ctx.unified_dependencies)
        previous_room_snapshot = ctx.project_room_service.create_snapshot()
        previous_registry = ctx.project_relationships
        try:
            related = tuple(
                rel for rel in ctx.project_relationships.relationships
                if rel.relationship_id == relationship.relationship_id
                or (
                    rel.relationship_type is RelationshipType.TERMINAL_NETWORK
                    and rel.terminal_id == relationship.terminal_id
                )
            )
            network_ids = {
                str(rel.network_id)
                for rel in related
                if rel.network_id
            }
            if not network_ids and relationship.network_id:
                network_ids.add(str(relationship.network_id))
            candidate = ctx.project_relationships
            for rel in related:
                candidate = candidate.without(rel.relationship_id)

            # Keep ROOM_NETWORK only while another room-terminal mapping still
            # connects that same room to that network.
            for rel in tuple(candidate.relationships):
                if (
                    rel.relationship_type is RelationshipType.ROOM_NETWORK
                    and rel.room_id == relationship.room_id
                    and rel.network_id in network_ids
                ):
                    still_used = any(
                        item.relationship_type is RelationshipType.ROOM_TERMINAL
                        and item.room_id == rel.room_id
                        and item.system_id == rel.system_id
                        and any(
                            terminal_link.relationship_type is RelationshipType.TERMINAL_NETWORK
                            and terminal_link.terminal_id == item.terminal_id
                            and terminal_link.network_id == rel.network_id
                            for terminal_link in candidate.relationships
                        )
                        for item in candidate.relationships
                    )
                    if not still_used:
                        candidate = candidate.without(rel.relationship_id)

            ctx.project_relationships = candidate
            reason = (
                f"Missing CAD source mapping for terminal {relationship.terminal_id}; "
                "terminal-to-room mapping was removed."
            )
            for network_id in sorted(network_ids):
                invalidate_for_network_change(
                    ctx,
                    next_state,
                    network_id=network_id,
                    affected_room_ids=(relationship.room_id,) if relationship.room_id else (),
                    reason=reason,
                    source_value={"removed_relationship_id": relationship.relationship_id},
                )

            if relationship.air_terminal_kind is AirTerminalKind.RETURN_GRILLE:
                return_records = next_state.get("return_terminals", [])
                for index, record in enumerate(return_records):
                    if (
                        isinstance(record, dict)
                        and str(record.get("return_grille_id") or "")
                        == str(relationship.air_terminal_id or "")
                        and str(record.get("system_id") or "")
                        == str(relationship.system_id or "")
                    ):
                        record = dict(record)
                        record["network_id"] = None
                        record["terminal_id"] = None
                        record["provenance"] = {
                            **dict(record.get("provenance") or {}),
                            "mapping_status": "STALE",
                            "mapping_stale_reason": reason,
                        }
                        return_records[index] = record

            self.project_relationships = candidate
        except (
            RelationshipContractError, KeyError, TypeError, ValueError, RuntimeError
        ) as exc:
            ctx.unified_dependencies.clear()
            ctx.unified_dependencies.update(previous_dependencies)
            ctx.project_relationships = previous_registry
            ctx.project_room_service.restore_snapshot(previous_room_snapshot)
            self.status.setText(f"CAD relationship removal blocked: {exc}")
            QMessageBox.warning(self, "CAD Relationship Removal Blocked", str(exc))
            return False

        self._p4_state = next_state
        self._unified_dependencies = ctx.unified_dependencies
        self.duct_design_page.set_project_network_state(
            self._p4_state, self.project_relationships
        )
        self._mark_project_dirty()
        self._refresh_relationship_diagnostics()
        self.status.setText(
            f"Missing CAD mapping {relationship_id} removed. Affected networks are STALE."
        )
        return True

    def _on_p4_relationship_resolution_requested(self, relationship_id: str) -> bool:
        """Confirm a stale CAD relationship only through the registry transition contract."""
        from integration.project_relationships import (
            RelationshipContractError,
            RelationshipStatus,
        )

        previous_registry = self.project_relationships
        try:
            relationship = previous_registry.get(str(relationship_id))
            if relationship is None:
                raise RelationshipContractError(
                    f"Relationship {relationship_id!r} is no longer present."
                )
            if relationship.status is not RelationshipStatus.STALE:
                raise RelationshipContractError(
                    "Only a stale relationship with retained source evidence can be confirmed."
                )
            if "source_entity_missing_from_revision" in relationship.stale_reasons:
                raise RelationshipContractError(
                    "The source CAD entity is missing from the current drawing revision. "
                    "Restore or remap it before confirming this relationship."
                )
            candidate_registry = previous_registry.with_status(
                str(relationship_id),
                RelationshipStatus.RESOLVED,
                actor="user",
                reason="User reviewed and confirmed the current CAD relationship evidence.",
            )
            self.project_relationships = candidate_registry
            diagnostics = self._refresh_relationship_diagnostics(validate=True)
            if diagnostics is None:
                raise RelationshipContractError(
                    "Project relationship validation did not return a report; confirmation was not committed."
                )
            if not diagnostics.is_valid:
                raise RelationshipContractError(
                    "Relationship confirmation did not pass project integrity validation: "
                    + "; ".join(item.message for item in diagnostics.errors)
                )
        except (RelationshipContractError, KeyError, TypeError, ValueError, RuntimeError) as exc:
            self.project_relationships = previous_registry
            self.duct_design_page.set_project_network_state(
                self._p4_state, self.project_relationships
            )
            self._refresh_relationship_diagnostics()
            self.status.setText(f"CAD relationship confirmation blocked: {exc}")
            QMessageBox.warning(self, "CAD Relationship Confirmation Blocked", str(exc))
            return False

        self.duct_design_page.set_project_network_state(
            self._p4_state, self.project_relationships
        )
        self._mark_project_dirty()
        self.status.setText(
            f"CAD relationship {relationship_id} confirmed. Review dependent network freshness."
        )
        return True

    def _p3_confirm(self):
        selected_room = self._p3_selected_room()
        selected_room_id = (
            str(selected_room["room_id"]) if selected_room is not None else None
        )
        row = self.p3_table.currentRow() if hasattr(self, "p3_table") else -1
        rows = self._p3_rows
        requirement = self._p3_requirement
        if (requirement is None or selected_room_id is None
                or self._p3_requirement_room_id != selected_room_id
                or not (0 <= row < len(rows))):
            self._p3_clear_requirement_state(
                "The selected room or engineering inputs changed. Reload requirements and candidates.")
            return
        evaluation = rows[row]
        if not evaluation.is_acceptable:
            QMessageBox.information(
                self, "Not Compatible",
                "Only a compatible candidate can be confirmed.")
            return
        selected_room = self._p3_selected_room()
        if (
            selected_room is None
            or str(requirement.room_id) != str(selected_room.get("room_id") or "")
            or str(requirement.system_id) != str(selected_room.get("system_id") or "")
        ):
            self._p3_reset_active_selection(
                "The selected room/system changed after candidate evaluation. "
                "Reload Requirements and request candidates again.")
            QMessageBox.warning(
                self, "Selection Context Changed",
                "The candidate list belongs to a different room/system. "
                "Reload requirements before confirming.")
            return
        from integration.equipment_cart_integration import (
            EquipmentCartError,
            confirm_equipment_selection,
        )

        ctx = self._equipment_context()
        try:
            selection = self.selection_service.confirm(
                requirement,
                evaluation,
                confirmed_by="user",
                expected_system_id=str(selected_room.get("system_id") or ""),
            )
            confirm_equipment_selection(
                ctx,
                selection,
                replace_existing=(selection.key in self._confirmed_selections),
                actor="user",
                reason="Confirmed equipment selection",
            )
        except (TypeError, ValueError, EquipmentCartError) as exc:
            QMessageBox.critical(self, "Confirmation Failed", str(exc))
            return
        self.project_relationships = ctx.project_relationships
        from integration.p4_dependency_coordinator import invalidate_for_equipment_change

        affected_room_ids = {
            str(selection.room_id),
            *(
                str(saved.room_id)
                for saved in self._confirmed_selections.values()
                if saved.equipment_id == selection.equipment_id
            ),
        }
        invalidate_for_equipment_change(
            ctx,
            self._p4_state,
            affected_room_ids=tuple(sorted(affected_room_ids)),
            reason=(
                f"Confirmed equipment selection {selection.selection_id} changed "
                "the equipment dependency."
            ),
            source_value={
                "equipment_id": selection.equipment_id,
                "selection_id": selection.selection_id,
            },
        )
        self.duct_design_page.set_project_network_state(self._p4_state, self.project_relationships)
        self._p3_revalidations.pop(selection.selection_id, None)
        self._mark_project_dirty()
        self._p3_render_saved()
        self._render_cart()
        self._refresh_relationship_diagnostics()
        self.p3_status.setText(
            f"Confirmed {selection.model} for {selection.room_name} "
            f"({selection.catalog_id}).")

    def _p3_revalidate_all(self):
        if not self._confirmed_selections:
            if hasattr(self, "p3_status"):
                self.p3_status.setText("No confirmed selections to revalidate.")
            return
        rooms = {record["room_id"]: record for record in self._p3_room_records()}
        revalidations = {}
        revalidation_errors = {}
        for selection in self._confirmed_selections.values():
            room = rooms.get(selection.room_id)
            requirement = (
                self._p3_requirement_for_room(room) if room is not None else None)
            try:
                revalidations[selection.selection_id] = (
                    self.selection_service.revalidate(selection, requirement))
            except Exception as exc:  # noqa: BLE001 - keep saved state visible
                logging.getLogger(__name__).exception(
                    "Phase 3 revalidation failed")
                revalidations[selection.selection_id] = None
                revalidation_errors[selection.selection_id] = (
                    f"{type(exc).__name__}: {exc}")
        self._p3_revalidations = revalidations
        self._p3_revalidation_errors = revalidation_errors
        self._p3_render_saved()
        attention = sum(
            1 for result in revalidations.values()
            if result is not None and result.needs_attention)
        failed = len(revalidation_errors)
        self.p3_status.setText(
            f"Revalidated {len(revalidations) - failed} selection(s); "
            f"{attention} need attention; {failed} revalidation failure(s).")

    def _p3_render_saved(self):
        if not hasattr(self, "p3_saved_table"):
            return
        selections = list(self._confirmed_selections.values())
        table = self.p3_saved_table
        table.setColumnCount(len(self.P3_SAVED_COLUMNS))
        table.setHorizontalHeaderLabels(self.P3_SAVED_COLUMNS)
        table.setRowCount(len(selections))
        for row, selection in enumerate(selections):
            result = self._p3_revalidations.get(selection.selection_id)
            error = getattr(self, "_p3_revalidation_errors", {}).get(
                selection.selection_id)
            staleness = (
                "REVALIDATION_FAILED" if error else
                str(result.status) if result is not None else "not checked")
            values = [
                f"{selection.room_name} ({selection.system_id})",
                selection.model,
                selection.manufacturer or "—",
                selection.catalog_id,
                selection.status,
                staleness,
            ]
            colour = QColor(
                "#ef4444" if error else
                "#34d399" if result is not None and not result.needs_attention
                else "#fbbf24")
            for column, text in enumerate(values):
                cell = QTableWidgetItem(str(text))
                cell.setForeground(QBrush(colour))
                table.setItem(row, column, cell)
        table.resizeColumnsToContents()

    def _project_selections(self):
        return [
            selection.to_dict()
            for selection in self._confirmed_selections.values()
        ]

    def _mark_project_dirty(self):
        if self._project_loading:
            return
        self._project_dirty = True
        cad_page = getattr(self, "cad_page", None)
        if cad_page is not None and hasattr(cad_page, "invalidate_spatial_routes"):
            cad_page.invalidate_spatial_routes()
        path_name = Path(self._project_path).name if self._project_path else "Untitled"
        self.setWindowTitle(f"{path_name} * — Duct DX Equipment Selector")

    def _on_energy_setting_changed(self, *_):
        self._mark_project_dirty()
        self._recompute_cart_costs()

    def _relationship_validation_context(self):
        """Build validator inputs from current authoritative project owners."""
        from duct_design.network.models import DuctNetwork
        from duct_design.orchestrator import network_from_mapping

        layouts = {}
        for system_id, item in (self.cart or {}).items():
            if not isinstance(item, dict):
                continue
            room_data = item.get("cad_room_data")
            if isinstance(room_data, dict):
                layouts[str(system_id)] = (room_data,)

        networks = []
        persisted_networks = (self._p4_state or {}).get("networks", {})
        if not isinstance(persisted_networks, dict):
            raise TypeError("Persisted P4 networks must be a mapping.")
        for network_id, entry in persisted_networks.items():
            if not isinstance(entry, dict) or not isinstance(entry.get("network"), dict):
                raise ValueError(
                    f"Persisted P4 network {network_id!r} has no valid network payload."
                )
            network = network_from_mapping(entry["network"])
            if network.network_id != network_id:
                raise ValueError(
                    f"Persisted P4 network key {network_id!r} does not match its network ID."
                )
            networks.append(network)

        active_network = getattr(self.cad_page, "_network", None)
        if active_network is not None:
            networks.append(active_network)
        unique_networks = []
        networks_by_id = {}
        for network in networks:
            if not isinstance(network, DuctNetwork):
                unique_networks.append(network)
                continue
            existing = networks_by_id.get(network.network_id)
            if existing is None:
                networks_by_id[network.network_id] = network
                unique_networks.append(network)
            elif existing != network:
                unique_networks.append(network)

        cad_drawings = self._current_cad_drawing_contexts()
        return {
            "relationships": self.project_relationships,
            "project_key": (
                str(Path(self._project_path).resolve()) if self._project_path else None
            ),
            "project_rooms": self.project_room_service,
            "room_layouts_by_system": layouts,
            "project_components": self.project_components,
            "networks": tuple(unique_networks),
            "cad_drawings": cad_drawings,
        }

    def _p6_fan_boundary_densities(self) -> dict[str, float]:
        """Return saved P4 fan-boundary densities in canonical kg/m3 for P6 review."""
        from duct_design.air_density import validate_air_density

        densities = {}
        for network_id, entry in (self._p4_state.get("networks") or {}).items():
            if not isinstance(entry, dict):
                continue
            snapshot = entry.get("result_snapshot")
            provenance = snapshot.get("provenance") if isinstance(snapshot, dict) else None
            calculation_inputs = provenance.get("calculation_inputs") if isinstance(provenance, dict) else None
            fan_boundary = calculation_inputs.get("fan_boundary") if isinstance(calculation_inputs, dict) else None
            options = calculation_inputs.get("options") if isinstance(calculation_inputs, dict) else None
            fittings = calculation_inputs.get("fittings") if isinstance(calculation_inputs, dict) else None
            if (
                not isinstance(fan_boundary, dict)
                or not isinstance(options, dict)
                or not isinstance(fittings, (list, tuple))
            ):
                continue
            value = fan_boundary.get("air_density_kg_m3")
            unit = fan_boundary.get("air_density_unit", "kg/m3")
            if value is None:
                continue
            densities[str(network_id)] = validate_air_density(value, unit)
        return densities

    def _build_p6_spatial_snapshot(self):
        """Build a fresh detached snapshot from the live canonical project state."""
        from duct_design.orchestrator import to_primitive
        from integration.project_cad_export import build_project_cad_export_snapshot
        from integration.project_cad_mapping_placements import (
            build_explicit_cad_mapping_placements,
        )
        from integration.project_cad_export_sources import build_project_cad_export_sources

        cad_data = self.cad_page.to_project_data()
        p4_state = dict(self._p4_state or {})
        network_entries = dict(p4_state.get("networks", {}) or {})
        active_network = getattr(self.cad_page, "_network", None)
        if active_network is not None:
            system_provider = getattr(self.cad_page, "_system_id_provider", None)
            active_system_id = (
                str(system_provider() or "").strip()
                if callable(system_provider) else ""
            )
            if not active_system_id:
                raise ValueError("The active CAD duct network has no confirmed system ID.")
            active_result = getattr(self.cad_page, "_engineering_result", None)
            network_result = getattr(active_result, "network_result", None)
            validation = getattr(network_result, "validation", None)
            dependency_status = (
                "CURRENT" if validation is not None and validation.is_valid else "INVALID"
            )
            mapped_room_ids = sorted(
                str(room_id) for room_id in getattr(self.cad_page, "_room_assignments", {})
            )
            network_payload = to_primitive(active_network)
            network_id = str(getattr(active_network, "network_id", "")).strip()
            if not network_id or not isinstance(network_payload, dict):
                raise ValueError("The active CAD duct network has no valid serialized identity.")
            existing = network_entries.get(network_id)
            result_snapshot = {
                "mapped_room_ids": mapped_room_ids,
                "dependency_status": dependency_status,
                "input_fingerprint": getattr(active_result, "input_fingerprint", None),
                "result_fingerprint": getattr(active_result, "result_fingerprint", None),
            }
            if existing is not None:
                if not isinstance(existing, dict):
                    raise ValueError(f"Persisted P4 network {network_id!r} has an invalid record.")
                if existing.get("network") != network_payload:
                    raise ValueError(
                        f"Active CAD network {network_id!r} conflicts with persisted P4 network data."
                    )
                if existing.get("system_id") != active_system_id:
                    raise ValueError(
                        f"Active CAD network {network_id!r} has a conflicting system identity."
                    )
                existing_record = dict(existing)
                prior_result = existing_record.get("result_snapshot")
                merged_result = dict(prior_result) if isinstance(prior_result, dict) else {}
                merged_result.update(result_snapshot)
                existing_record["result_snapshot"] = merged_result
                network_entries[network_id] = existing_record
            else:
                network_entries[network_id] = {
                    "network": network_payload,
                    "system_id": active_system_id,
                    "result_snapshot": result_snapshot,
                }
        p4_state["networks"] = network_entries
        sources = build_project_cad_export_sources(
            cad_source_path=cad_data.get("source_path"),
            cad_target_units=self.cad_page.unit_combo.currentData(),
            project_room_service=self.project_room_service,
            project_relationships=self.project_relationships,
            cart=self.cart,
        )
        verified_placements = list(sources.verified_placements)
        if active_network is not None:
            from duct_design.cad.qt_page import _TARGET_TO_METERS

            units = self.cad_page.unit_combo.currentData()
            scale = _TARGET_TO_METERS.get(units)
            if scale is None:
                raise ValueError("Explicit CAD target units are required for spatial route anchors.")
            try:
                raw_mapping = json.loads(cad_data.get("mapping_json", ""))
            except (TypeError, json.JSONDecodeError) as exc:
                raise ValueError("The active CAD mapping JSON is not valid.") from exc
            if not isinstance(raw_mapping, dict):
                raise ValueError("The active CAD mapping must be a JSON object.")

            def add_verified_placement(candidate):
                identity = (
                    candidate.entity_type, candidate.entity_id,
                    candidate.system_id, candidate.room_id,
                )
                for existing_placement in verified_placements:
                    existing_identity = (
                        existing_placement.entity_type, existing_placement.entity_id,
                        existing_placement.system_id, existing_placement.room_id,
                    )
                    if existing_identity != identity:
                        continue
                    if (
                        not math.isclose(existing_placement.x_m, candidate.x_m, rel_tol=0.0, abs_tol=1e-9)
                        or not math.isclose(existing_placement.y_m, candidate.y_m, rel_tol=0.0, abs_tol=1e-9)
                    ):
                        raise ValueError(
                            f"CAD mapping conflicts with an existing verified placement for {candidate.entity_id!r}."
                        )
                    return
                verified_placements.append(candidate)

            mapping_placements = build_explicit_cad_mapping_placements(
                mapping=raw_mapping,
                target_to_m_scale=scale,
                system_id=active_system_id,
                mapped_room_ids=mapped_room_ids,
                relationships=self.project_relationships.relationships,
            )
            mapped_terminal_ids = {
                row.get("terminal_id")
                for row in raw_mapping.get("terminal_mappings", ())
                if isinstance(row, dict)
            }
            network_terminal_ids = {
                terminal.terminal_id for terminal in active_network.terminals
            }
            if mapped_terminal_ids != network_terminal_ids:
                raise ValueError(
                    "The active CAD terminal mapping must cover the P4 network's exact terminal inventory."
                )
            for candidate in mapping_placements:
                add_verified_placement(candidate)
        return build_project_cad_export_snapshot(
            project_room_service=self.project_room_service,
            project_relationships=self.project_relationships,
            confirmed_selections=self._confirmed_selections,
            cart=self.cart,
            project_components=self.project_components,
            p4_state=p4_state,
            unified_dependencies=self._unified_dependencies,
            project_key=(
                str(Path(self._project_path).resolve()) if self._project_path else None
            ),
            project_name=(
                Path(self._project_path).stem if self._project_path else None
            ),
            units="meters",
            cad_drawings=sources.cad_drawings,
            verified_placements=tuple(verified_placements),
        )

    def _current_cad_drawing_contexts(self):
        from hashlib import sha256

        contexts = []
        drawing_contexts = getattr(self, "_cad_drawing_contexts", {}) or {}
        drawing_sources = getattr(self, "_cad_drawing_sources", {}) or {}
        for key in sorted(drawing_contexts):
            source = drawing_sources.get(key)
            if source is None:
                logging.getLogger(__name__).warning(
                    "CAD drawing context %r has no persisted source evidence; withholding it.",
                    key,
                )
                continue
            try:
                fingerprint = sha256(Path(source["source_path"]).read_bytes()).hexdigest()
            except OSError as exc:
                logging.getLogger(__name__).warning(
                    "CAD drawing %s/%s is unavailable: %s", key[0], key[1], exc,
                )
                continue
            if fingerprint != source["import_fingerprint"]:
                logging.getLogger(__name__).warning(
                    "CAD drawing %s/%s source fingerprint changed; withholding its context.",
                    key[0], key[1],
                )
                continue
            contexts.append(drawing_contexts[key])
        return tuple(contexts)

    @staticmethod
    def _restore_cad_drawing_sources(raw_sources):
        """Rebuild only CAD contexts whose persisted source fingerprint still matches."""
        from hashlib import sha256

        from duct_design.cad.io import import_dxf
        from integration.referential_integrity import CadDrawingContext

        if raw_sources is None:
            raw_sources = []
        if not isinstance(raw_sources, list):
            raise ValueError("Persisted CAD drawing sources must be an array.")

        sources = {}
        contexts = {}
        for index, raw in enumerate(raw_sources):
            if not isinstance(raw, dict):
                raise ValueError(f"Persisted CAD drawing source {index} must be an object.")
            drawing_id = raw.get("drawing_id")
            session_id = raw.get("session_id")
            revision = raw.get("revision")
            fingerprint = raw.get("import_fingerprint")
            source_path = raw.get("source_path")
            if any(
                not isinstance(value, str) or not value.strip()
                for value in (drawing_id, session_id, revision, fingerprint, source_path)
            ):
                raise ValueError(
                    f"Persisted CAD drawing source {index} has incomplete identity or path evidence."
                )
            if revision != f"sha256:{fingerprint}":
                raise ValueError(
                    f"Persisted CAD drawing source {drawing_id!r} has inconsistent revision evidence."
                )

            key = (drawing_id, session_id)
            if key in sources:
                raise ValueError(f"Duplicate persisted CAD drawing scope {key!r}.")
            source = {
                "drawing_id": drawing_id,
                "session_id": session_id,
                "revision": revision,
                "import_fingerprint": fingerprint,
                "source_path": str(Path(source_path).resolve()),
            }
            sources[key] = source

            try:
                before = Path(source["source_path"]).read_bytes()
            except OSError as exc:
                logging.getLogger(__name__).warning(
                    "CAD drawing %s/%s is unavailable: %s",
                    drawing_id, session_id, exc,
                )
                continue
            before_fingerprint = sha256(before).hexdigest()
            if before_fingerprint != fingerprint:
                logging.getLogger(__name__).warning(
                    "CAD drawing %s/%s source fingerprint changed; withholding its context.",
                    drawing_id, session_id,
                )
                continue
            try:
                cad_import = import_dxf(source["source_path"], target_units="meters")
                after_fingerprint = sha256(
                    Path(source["source_path"]).read_bytes()
                ).hexdigest()
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                logging.getLogger(__name__).warning(
                    "CAD drawing %s/%s could not be reloaded: %s",
                    drawing_id, session_id, exc,
                )
                continue
            if after_fingerprint != fingerprint:
                logging.getLogger(__name__).warning(
                    "CAD drawing %s/%s changed while loading; withholding its context.",
                    drawing_id, session_id,
                )
                continue
            contexts[key] = CadDrawingContext(drawing_id, cad_import, session_id)
        return sources, contexts

    def _cad_drawing_sources_for_save(self):
        return [
            dict(self._cad_drawing_sources[key])
            for key in sorted(self._cad_drawing_sources)
        ]

    def _remember_cad_drawing_source(self, source_path, identity, cad_import):
        from integration.referential_integrity import CadDrawingContext

        key = (identity.drawing_id, identity.session_id)
        source = {
            "drawing_id": identity.drawing_id,
            "session_id": identity.session_id,
            "revision": identity.revision,
            "import_fingerprint": identity.import_fingerprint,
            "source_path": str(Path(source_path).resolve()),
        }
        self._cad_drawing_sources[key] = source
        self._cad_drawing_contexts[key] = CadDrawingContext(
            identity.drawing_id, cad_import, identity.session_id,
        )

    def _refresh_relationship_diagnostics(self, *, validate=False):
        """Refresh the existing CAD page's read-only relationship context."""
        page = getattr(self, "cad_page", None)
        if page is None:
            return None
        page.set_relationship_diagnostics_context(
            self._relationship_validation_context(),
            project_token=(
                str(Path(self._project_path).resolve()) if self._project_path else None
            ),
        )
        return page.refresh_relationship_diagnostics() if validate else None

    def _confirm_project_discard(self):
        if not self._project_dirty:
            return True
        answer = QMessageBox.question(
            self, "Unsaved Project Changes",
            "Save changes to the current project before continuing?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save)
        if answer == QMessageBox.Save:
            return self.save_project()
        return answer == QMessageBox.Discard

    def _track_thread(self, worker, *, background=False):
        """Own a worker until its actual QThread lifecycle has finished.

        Do not use a worker's application-level result signal for cleanup:
        QThread already has a built-in ``finished`` signal, and application
        result signals may be emitted before ``run()`` has returned.
        """
        (self._background_threads if background else self._active_threads).add(worker)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(
            lambda thread=worker: self._on_thread_finished(thread))
        return worker

    def _on_thread_finished(self, worker):
        self._active_threads.discard(worker)
        self._background_threads.discard(worker)
        if getattr(self, "ocr", None) is worker:
            self.ocr = None
            if self._search_requested_after_extraction and not self._shutdown_requested:
                self._search_requested_after_extraction = False
                QTimer.singleShot(0, self.search)
        if getattr(self, "_diffuser_worker", None) is worker:
            self._diffuser_worker = None
            pending = self._pending_diffuser_request
            self._pending_diffuser_request = None
            if pending is not None and not self._shutdown_requested:
                snapshot, sys_name, replace = pending
                QTimer.singleShot(
                    0, lambda: self._start_diffuser_worker(
                        snapshot, sys_name, replace))
        if getattr(self, "_search_worker", None) is worker:
            self._search_worker = None
            pending = self._pending_search_snapshot
            self._pending_search_snapshot = None
            if pending is not None and not self._shutdown_requested:
                QTimer.singleShot(0, lambda: self._start_search_worker(pending))
        if getattr(self, "_catalog_verification_worker", None) is worker:
            self._catalog_verification_worker = None
        if getattr(self, "_shutdown_requested", False):
            QTimer.singleShot(0, self._finish_shutdown_if_ready)

    def _cancel_all_workers(self):
        """Request cooperative interruption without destroying QThread objects."""
        for worker in tuple(self._active_threads | self._background_threads):
            if worker.isRunning():
                worker.requestInterruption()

    def _finish_shutdown_if_ready(self):
        if not self._shutdown_requested or self._active_threads or self._background_threads:
            if self._shutdown_requested:
                QTimer.singleShot(25, self._finish_shutdown_if_ready)
            return
        self._shutdown_accepted = True
        self.close()

    def save_project(self, path=None, *, save_as=False):
        """Save the current equipment cart and room layouts to a project file."""
        target = path or (None if save_as else self._project_path)
        if target is None:
            target, _ = QFileDialog.getSaveFileName(
                self, "Save Duct DX Project", "untitled.ductdx",
                "Duct DX Project (*.ductdx);;JSON Files (*.json)")
            if not target:
                return False
        target = Path(target)
        if not target.suffix:
            target = target.with_suffix(".ductdx")
        if target.exists() and (
                save_as or self._project_path is None
                or target.resolve() != Path(self._project_path).resolve()):
            answer = QMessageBox.question(
                self, "Replace Existing Project?",
                f"The file already exists:\n{target}\n\nReplace it?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return False
        try:
            document = create_project_document(
                self.cart, self._project_settings(), self.systems,
                project_name=target.stem,
                selection_inputs=self._project_selection_inputs(),
                selections=self._project_selections(),
                engineering_data={
                    "duct_design": self.duct_design_page.to_project_data(),
                    "cad": self.cad_page.to_project_data(),
                    **({"room_engineering": self.room_engineering_result}
                       if self.room_engineering_result is not None else {}),
                    "hap_import_lifecycle": self._hap_import_lifecycle,
                    "unified_dependencies": self._unified_dependencies,
                    "unified_room_registry": self.project_room_service.to_dict(),
                    "project_components": self.project_components,
                    "project_relationships": self.project_relationships.to_dict(),
                    "cad_drawing_sources": self._cad_drawing_sources_for_save(),
                    **({"p4_state": self._p4_state}
                       if any(self._p4_state.values()) else {}),
                })
            write_project_file(target, document)
        except (ProjectFileError, OSError) as exc:
            QMessageBox.critical(self, "Project Save Failed", str(exc))
            return False
        self._project_path = str(target)
        self.project_room_service.rebind_project_context(str(target.resolve()))
        self._project_dirty = False
        self.setWindowTitle(f"{target.name} — Duct DX Equipment Selector")
        self._refresh_relationship_diagnostics()
        self.status.setText(f"Project saved: {target}")
        self.status.setStyleSheet("color: #34d399;")
        return True

    def open_project(self, path=None):
        """Validate a project fully before replacing the active application state."""
        source = path
        if source is None:
            source, _ = QFileDialog.getOpenFileName(
                self, "Open Duct DX Project", "",
                "Duct DX Project (*.ductdx);;"
                "Duct DX Backup (*.ductdx.bak);;"
                "JSON Files (*.json)")
            if not source:
                return False
        try:
            document = read_project_file(source)
            cart, systems, settings, selection_inputs = (
                restore_project_state(document))
            selections = restore_selections(document)
            engineering_data = restore_engineering_data(document)
            unified_dependencies = restore_dependency_state(document)
            room_registry = restore_room_registry(document)
            project_components = restore_project_components(document)
            project_relationships = restore_project_relationships(document)
            p4_state = restore_p4_state(document)
            cad_drawing_sources, cad_drawing_contexts = self._restore_cad_drawing_sources(
                engineering_data.get("cad_drawing_sources")
            )
            staged_registry = ProjectRoomService()
            staged_registry.restore_dict(
                room_registry, project_key=str(Path(source).resolve()))
        except (ProjectFileError, OSError, ValueError, TypeError, KeyError) as exc:
            message = str(exc)
            backup = project_backup_path(source)
            if backup.is_file():
                message += (
                    "\n\nA previous project save is available at:\n"
                    f"{backup}\nOpen that backup explicitly to recover it."
                )
            QMessageBox.critical(self, "Project Open Failed", message)
            return False
        try:
            self._validate_project_settings(settings)
            self._validate_project_selection_inputs(selection_inputs)
        except ProjectFileError as exc:
            QMessageBox.critical(self, "Project Open Failed", str(exc))
            return False
        if not self._confirm_project_discard():
            return False

        previous = {
            "cart": self.cart,
            "systems": self.systems,
            "raw": self.raw,
            "loaded_path": self._loaded_path,
            "path": self._project_path,
            "dirty": self._project_dirty,
            "auto_system_n": self._auto_system_n,
            "current_system_idx": self._current_system_idx,
            "floor_area_ft2": getattr(self, "_current_floor_area", 0.0),
            "settings": self._project_settings(),
            "selection_inputs": self._project_selection_inputs(),
            "selections": dict(self._confirmed_selections),
            "project_components": self.project_components,
            "project_relationships": self.project_relationships,
            "unified_dependencies": self._unified_dependencies,
            "p4_state": self._p4_state,
            "cad_drawing_sources": self._cad_drawing_sources,
            "cad_drawing_contexts": self._cad_drawing_contexts,
            "engineering_data": {
                "duct_design": self.duct_design_page.to_project_data(),
                "cad": self.cad_page.to_project_data(),
                "room_engineering": self.room_engineering_result,
                "hap_import_lifecycle": self._hap_import_lifecycle,
            },
        }
        self._project_loading = True
        # A project replacement is a hard boundary for diffuser work: stop any
        # debounced request and invalidate the previous project's worker
        # generation before the cart/system state is replaced. Otherwise a
        # same-named system in the new project can inherit a stale pending flag
        # (or accept a late result) from the project that was just closed.
        diffuser_timer = getattr(self, "_diff_calc_timer", None)
        if diffuser_timer is not None:
            diffuser_timer.stop()
        cancel_diffuser_worker = getattr(
            self, "_cancel_diffuser_worker", None)
        if callable(cancel_diffuser_worker):
            cancel_diffuser_worker()
        self._pending_diffuser_request = None
        self._pending_diffuser_result = None
        apply_error = None
        rollback_error = None
        try:
            self.cart = cart
            self.systems = systems
            self._confirmed_selections = {
                selection.key: selection for selection in selections}
            self.raw = ""
            self._loaded_path = None
            self._project_path = str(source)
            self._auto_system_n = 0
            self._current_system_idx = -1
            self._apply_project_settings(settings)
            self._apply_project_selection_inputs(selection_inputs)
            self.room_engineering_result = engineering_data.get("room_engineering")
            self._hap_import_lifecycle = engineering_data.get(
                "hap_import_lifecycle", {"current": None, "history": []})
            self.project_components = project_components
            self.project_relationships = project_relationships
            self._unified_dependencies = unified_dependencies
            self._p4_state = p4_state
            self.duct_design_page.set_project_network_state(self._p4_state, self.project_relationships)
            self._cad_drawing_sources = cad_drawing_sources
            self._cad_drawing_contexts = cad_drawing_contexts
            self._project_dirty = False
            self._render_systems_table()
            self._render_cart()
            self._render_diffusers_summary_table()
            self._refresh_shell()
            self._p3_after_project_load()
            self.duct_design_page.restore_project_data(
                engineering_data.get("duct_design"))
            self.cad_page.restore_project_data(engineering_data.get("cad", {}))
        except (ProjectFileError, OSError, ValueError, TypeError, KeyError,
                RuntimeError, sqlite3.Error) as exc:
            apply_error = exc
            self.cart = previous["cart"]
            self.systems = previous["systems"]
            self._confirmed_selections = dict(previous["selections"])
            self.project_components = previous["project_components"]
            self.project_relationships = previous["project_relationships"]
            self._unified_dependencies = previous["unified_dependencies"]
            self._p4_state = previous["p4_state"]
            self.duct_design_page.set_project_network_state(self._p4_state, self.project_relationships)
            self._cad_drawing_sources = previous["cad_drawing_sources"]
            self._cad_drawing_contexts = previous["cad_drawing_contexts"]
            self.raw = previous["raw"]
            self._loaded_path = previous["loaded_path"]
            self._project_path = previous["path"]
            self._project_dirty = previous["dirty"]
            self._auto_system_n = previous["auto_system_n"]
            self._current_system_idx = previous["current_system_idx"]
            self.room_engineering_result = previous["engineering_data"].get("room_engineering")
            self._hap_import_lifecycle = previous["engineering_data"].get(
                "hap_import_lifecycle", {"current": None, "history": []})
            self._current_floor_area = previous["floor_area_ft2"]
            try:
                self._apply_project_settings(previous["settings"])
                self._apply_project_selection_inputs(
                    previous["selection_inputs"])
                self._render_systems_table()
                self._render_cart()
                self._render_diffusers_summary_table()
                self._refresh_shell()
                self._p3_after_project_load()
                self.duct_design_page.restore_project_data(
                    previous["engineering_data"].get("duct_design"))
                self.cad_page.restore_project_data(
                    previous["engineering_data"].get("cad", {}))
            except (ProjectFileError, OSError, ValueError, TypeError, KeyError,
                    RuntimeError, sqlite3.Error) as restore_exc:
                rollback_error = restore_exc
        finally:
            self._project_loading = False
        if apply_error is not None:
            message = f"Could not apply project: {apply_error}"
            if rollback_error is not None:
                message += (
                    "\nThe previous project could not be fully redrawn: "
                    f"{rollback_error}")
            QMessageBox.critical(self, "Project Open Failed", message)
            return False
        self.project_room_service.set_project_context(str(Path(source).resolve()))
        self.project_room_service.restore_dict(
            room_registry, project_key=str(Path(source).resolve()))
        self._refresh_relationship_diagnostics(validate=True)
        self._render_project_rooms()
        self.setWindowTitle(f"{Path(source).name} — Duct DX Equipment Selector")
        warnings = [
            f"{name}: " + "; ".join(
                item["cad_room_data"].get("layout_validation_errors", []))
            for name, item in cart.items()
            if item.get("cad_room_data", {}).get("layout_validation_errors")
        ]
        if warnings:
            QMessageBox.warning(
                self, "Project Opened with Layout Warnings",
                "Saved diffuser coordinates were preserved and require review:\n\n"
                + "\n".join(warnings))
            self.status.setText("Project opened; one or more diffuser layouts need review.")
            self.status.setStyleSheet("color: #fbbf24;")
        else:
            self.status.setText(f"Project opened: {source}")
            self.status.setStyleSheet("color: #34d399;")
        return True

    def _validate_project_settings(self, settings):
        for key, widget in (
                ("diffuser_application", self.diff_app_combo),
                ("diffuser_type", self.diff_type_combo)):
            if widget.findText(settings[key]) < 0:
                raise ProjectFileError(
                    f"Unsupported project setting {key}: {settings[key]!r}.")
        for key, widget in (
                ("diffuser_max_nc", self.diff_max_nc),
                ("diffuser_max_dp_inwg", self.diff_max_dp),
                ("energy_hours_per_year", self.hours_per_year),
                ("diffuser_room_width_ft", self.diff_width),
                ("diffuser_room_length_ft", self.diff_length),
                ("diffuser_ceiling_height_ft", self.diff_height)):
            if not widget.minimum() <= settings[key] <= widget.maximum():
                raise ProjectFileError(
                    f"Project setting {key} is outside the supported range.")

    def _apply_project_settings(self, settings):
        self._validate_project_settings(settings)
        bindings = (
            ("diffuser_application", self.diff_app_combo, "text"),
            ("diffuser_type", self.diff_type_combo, "text"),
            ("diffuser_max_nc", self.diff_max_nc, "value"),
            ("diffuser_max_dp_inwg", self.diff_max_dp, "value"),
            ("energy_hours_per_year", self.hours_per_year, "value"),
            ("energy_tariff", self.tariff, "text"),
            ("energy_currency", self.currency_sym, "text"),
            ("diffuser_room_width_ft", self.diff_width, "value"),
            ("diffuser_room_length_ft", self.diff_length, "value"),
            ("diffuser_ceiling_height_ft", self.diff_height, "value"),
        )
        for key, widget, setter_kind in bindings:
            if key not in settings:
                continue
            widget.blockSignals(True)
            try:
                if setter_kind == "text":
                    setter = getattr(
                        widget, "setCurrentText", None) or widget.setText
                    setter(str(settings[key]))
                elif setter_kind == "value":
                    widget.setValue(settings[key])
            finally:
                widget.blockSignals(False)

    def _validate_project_selection_inputs(self, inputs):
        for key, widget in (
                ("catalog_family", self.catalog_family),
                ("phase", self.phase),
                ("outdoor_temperature", self.outdoor_temp),
                ("fan_speed", self.fan_speed)):
            if widget.findText(inputs[key]) < 0:
                raise ProjectFileError(
                    f"Unsupported project input {key}: {inputs[key]!r}.")
        for key, widget in (
                ("capacity_margin_percent", self.capm),
                ("airflow_margin_percent", self.afm),
                ("sensible_margin_percent", self.safm)):
            if not widget.minimum() <= inputs[key] <= widget.maximum():
                raise ProjectFileError(
                    f"Project input {key} is outside the supported range.")

        validation_status = inputs.get("validation_status", "VALID")
        if validation_status not in {
                "VALID", "VALID_WITH_WARNINGS", "INVALID",
                "MANUALLY_OVERRIDDEN"}:
            raise ProjectFileError(
                f"Unsupported HAP validation status: {validation_status!r}.")
        for key in ("validation_warnings", "validation_critical_errors"):
            issues = inputs.get(key, [])
            if (not isinstance(issues, list)
                    or any(not isinstance(issue, str) for issue in issues)):
                raise ProjectFileError(
                    f"Project input {key} must be an array of strings.")
        override_reason = inputs.get("validation_override_reason")
        if (override_reason is not None
                and not isinstance(override_reason, str)):
            raise ProjectFileError(
                "Project input validation_override_reason must be a string or null.")
        if not isinstance(inputs.get("esp_source", ""), str):
            raise ProjectFileError("Project input esp_source must be a string.")

    def _apply_project_selection_inputs(self, inputs):
        self._validate_project_selection_inputs(inputs)
        bindings = (
            ("total_btu", self.btu, "text"),
            ("sensible_btu", self.sens, "text"),
            ("cfm", self.cfm, "text"),
            ("heating_btu", self.heat, "text"),
            ("esp", self.esp, "text"),
            ("max_sound", self.max_sound, "text"),
            ("ceiling_void_mm", self.ceiling_void, "text"),
            ("ceiling_allowance_mm", self.ceiling_clear, "text"),
            ("drain_run_m", self.drain_run, "text"),
            ("catalog_family", self.catalog_family, "text"),
            ("phase", self.phase, "text"),
            ("outdoor_temperature", self.outdoor_temp, "text"),
            ("fan_speed", self.fan_speed, "text"),
            ("capacity_margin_percent", self.capm, "value"),
            ("airflow_margin_percent", self.afm, "value"),
            ("sensible_margin_percent", self.safm, "value"),
        )
        for key, widget, setter_kind in bindings:
            widget.blockSignals(True)
            try:
                if setter_kind == "text":
                    setter = getattr(
                        widget, "setCurrentText", None) or widget.setText
                    setter(str(inputs[key]))
                else:
                    widget.setValue(inputs[key])
            finally:
                widget.blockSignals(False)
        if hasattr(self, "esp_source"):
            self.esp_source.blockSignals(True)
            try:
                self.esp_source.setText(str(inputs.get("esp_source") or ""))
            finally:
                self.esp_source.blockSignals(False)
        self._esp_is_estimate = False
        esp_input = str(inputs.get("esp") or "").strip()
        esp_reference = str(inputs.get("esp_source") or "").strip()
        source_kind = str(inputs.get("esp_source_kind") or "")
        self._esp_value_origin = (
            source_kind if source_kind in {"HAP_IMPORT", "USER_ENTERED", "PRELIMINARY"}
            else (
                "HAP_IMPORT" if esp_reference.startswith("HAP report ")
                else "USER_ENTERED" if esp_input
                else "MISSING"
            )
        )
        self._esp_provenance_status = (
            "SOURCE_RECORDED" if esp_reference
            else "USER_ENTERED_SOURCE_NOT_CAPTURED" if esp_input
            else "MISSING"
        )
        self.ceiling_enforce.blockSignals(True)
        try:
            self.ceiling_enforce.setChecked(inputs["ceiling_enforce"])
        finally:
            self.ceiling_enforce.blockSignals(False)
        self._current_floor_area = inputs["floor_area_ft2"]
        self._hap_validation_status = inputs.get("validation_status", "VALID")
        self._hap_validation_warnings = tuple(
            inputs.get("validation_warnings", []))
        self._hap_validation_critical_errors = tuple(
            inputs.get("validation_critical_errors", []))
        self._hap_validation_issues = tuple(
            list(self._hap_validation_warnings)
            + list(self._hap_validation_critical_errors))
        self._hap_validation_override_reason = inputs.get(
            "validation_override_reason")

    # ── drag & drop: drop a HAP report or a saved project on the window ──
    HAP_DROP_EXTS = (
        ".rtf", ".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff")
    PROJECT_DROP_EXTS = (".ductdx", ".json")

    def _dropped_files(self, mime):
        paths = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
        project = [p for p in paths
                   if Path(p).suffix.lower() in self.PROJECT_DROP_EXTS]
        hap = [p for p in paths
               if Path(p).suffix.lower() in self.HAP_DROP_EXTS]
        return project, hap

    def dragEnterEvent(self, event):
        project, hap = self._dropped_files(event.mimeData())
        if project or hap:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        project, hap = self._dropped_files(event.mimeData())
        if not (project or hap):
            event.ignore()
            return
        event.acceptProposedAction()
        # Defer so a dialog never blocks the file manager's drag operation.
        if project:
            QTimer.singleShot(0, lambda p=project[0]: self.open_project(p))
        else:
            QTimer.singleShot(
                0, lambda p=hap[0], n=len(hap): self._load_dropped_hap(p, n))

    def _load_dropped_hap(self, path, n_dropped=1):
        if not self.upload.isEnabled():
            self.status.setText("⏳ Still parsing the previous report — try again in a moment.")
            return
        self._start_extraction(path, batch=True)
        if n_dropped > 1:
            self.status.setText(
                f"⟳ Parsing {Path(path).name} (only the first of "
                f"{n_dropped} dropped files is loaded)...")

    def closeEvent(self, event):
        if (self._shutdown_accepted
                and not self._active_threads
                and not self._background_threads):
            event.accept()
            return
        if self._shutdown_accepted:
            self._shutdown_accepted = False
        if self._shutdown_requested:
            event.ignore()
            return
        if self._confirm_project_discard():
            self._shutdown_requested = True
            self._diffuser_auto_active = False
            self._diffuser_auto_queue = []
            self._cancel_diffuser_worker()
            self._cancel_all_workers()
            if self._active_threads or self._background_threads:
                self.status.setText("Closing after active calculations finish…")
                event.ignore()
                QTimer.singleShot(0, self._finish_shutdown_if_ready)
            else:
                self._shutdown_accepted = True
                event.accept()
        else:
            event.ignore()

    def field(self, layout, label, value=""):
        row = QHBoxLayout()
        row.addWidget(QLabel(label))
        x = QLineEdit(value)
        x.setPlaceholderText("Enter value")
        row.addWidget(x)
        layout.addLayout(row)
        return x

    def spin(self, layout, label, lo, hi, val):
        row = QHBoxLayout()
        row.addWidget(QLabel(label))
        x = QDoubleSpinBox()
        x.setRange(lo, hi)
        x.setValue(val)
        x.setSuffix(" %")
        row.addWidget(x)
        layout.addLayout(row)
        return x

    def combo(self, layout, label, items):
        row = QHBoxLayout()
        row.addWidget(QLabel(label))
        x = QComboBox()
        x.addItems(items)
        row.addWidget(x)
        layout.addLayout(row)
        return x

    def open_esp_calculator(self):
        try:
            cfm_val = float(self.cfm.text().replace(",", "") or 0)
        except (TypeError, ValueError):
            cfm_val = 0.0
        dlg = ESPDialog(self, initial_cfm=cfm_val)
        if dlg.exec():
            esp = dlg.get_esp()
            if esp is not None:
                self.esp.blockSignals(True)
                try:
                    self.esp.setText(f"{esp:.3f}")
                finally:
                    self.esp.blockSignals(False)
                self._esp_is_estimate = True
                self._esp_provenance_status = "PRELIMINARY_CALCULATOR_ESTIMATE"
                self._esp_value_origin = "PRELIMINARY"
                if hasattr(self, "esp_source"):
                    self.esp_source.blockSignals(True)
                    try:
                        self.esp_source.clear()
                    finally:
                        self.esp_source.blockSignals(False)
                if hasattr(self, "p3_table"):
                    self._p3_load_requirement()
                self.status.setText(
                    f"Preliminary ESP estimate: {esp:.3f} in.wg. "
                    "Enter a documented value before equipment selection."
                )
                self.status.setStyleSheet("color: #fbbf24;")
                if esp > 0.40:
                    QMessageBox.warning(
                        self,
                        "High ESP",
                        f"ESP = {esp:.3f} in.wg\n\nMaximum for Duct DX = 0.40 in.wg\n\nConsider an AHU or FCU.",
                    )

    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select HAP Report",
            "",
            "Reports (*.rtf *.RTF *.pdf *.PDF *.png *.PNG *.jpg *.JPG *.jpeg *.JPEG "
            "*.bmp *.tif *.tiff)",
        )
        if path:
            self._start_extraction(path, batch=False)

    def _start_extraction(self, path, batch):
        """Route the file to the right engine by type (RTF/PDF/image)."""
        ext = Path(path).suffix.lower()
        if ext not in (
            ".rtf",
            ".pdf",
            ".png",
            ".jpg",
            ".jpeg",
            ".bmp",
            ".tif",
            ".tiff",
        ):
            QMessageBox.warning(self, "Unsupported file", ui_shell.unsupported_text())
            return
        preferred = self.extractor_combo.currentText()
        engine_name, extractor = pick_extractor(path, self._extractor_map, preferred)
        if extractor is None:
            QMessageBox.warning(
                self,
                "No engine",
                "No available extraction engine can read this file type.\n\n"
                "Supported formats:\nRTF, PDF, PNG, JPG, JPEG",
            )
            return
        self._loaded_path = path
        self.hap_path.setText(path)
        ui_shell.set_preview(self, path)
        self.upload.setEnabled(False)
        self.batch_upload_btn.setEnabled(False)
        self.manual_btn.setEnabled(False)
        self.status.setText(f"⟳ Parsing HAP report ({engine_name})...")
        self.status.setStyleSheet("")
        previous = self.ocr
        if previous is not None and previous.isRunning():
            previous.requestInterruption()
        self._extraction_generation += 1
        generation = self._extraction_generation
        self.ocr = ExtractorWorker(path, extractor, batch=batch)
        self._track_thread(self.ocr)
        self.ocr.progress.connect(
            lambda v: self.status.setText(f"⟳ Parsing HAP report... {v}%")
        )
        if batch:
            self.ocr.batch_ready.connect(
                lambda text, token=generation:
                self._on_batch_extract_done_if_current(token, text))
            self.ocr.error.connect(
                lambda msg, token=generation:
                self._on_batch_error_if_current(token, msg))
        else:
            self.ocr.result_ready.connect(
                lambda text, result, token=generation:
                self._on_extract_done_if_current(token, text, result))
            self.ocr.error.connect(
                lambda msg, token=generation:
                self._ocr_fail_if_current(token, msg))
        self.ocr.start()

    def _on_extract_done_if_current(self, generation, text, result):
        if generation == self._extraction_generation and not self._shutdown_requested:
            self._on_extract_done(text, result)

    def _on_batch_extract_done_if_current(self, generation, text):
        if generation == self._extraction_generation and not self._shutdown_requested:
            self._on_batch_extract_done(text)

    def _ocr_fail_if_current(self, generation, message):
        if generation == self._extraction_generation and not self._shutdown_requested:
            self.ocr_fail(message)

    def _on_batch_error_if_current(self, generation, message):
        if generation == self._extraction_generation and not self._shutdown_requested:
            self._on_batch_error(message)

    def open_manual_input(self):
        dlg = ManualInputDialog(self)
        if dlg.exec():
            result = dlg.get_result()
            if result:
                self.debug.setPlainText("Manual input / pasted text (no OCR).")
                self.raw = ""
                self._apply_result(result)

    def _record_hap_import(self, text):
        """Run the same provenance and invalidation lifecycle for every HAP path."""
        previous_room_result = self.room_engineering_result
        filename, digest = source_identity(getattr(self, "_loaded_path", None), text)
        lifecycle = getattr(self, "_hap_import_lifecycle", {}) or {}
        history = list(lifecycle.get("history") or [])
        import_revision = max(
            (int(item.get("import_revision", 0)) for item in history
             if isinstance(item, dict)), default=0) + 1
        try:
            _parsed, room_result = import_hap_text(
                text, report_id=f"{filename}#{digest}")
            current_room_result = room_result.to_dict()
            lifecycle_event = reconcile_hap_import(
                self.project_room_service, previous_room_result,
                current_room_result, filename=filename, sha256_digest=digest,
                import_revision=import_revision)
            from integration.hap_room_synchronization import (
                HapRoomSynchronizationRequest, synchronize_hap_rooms,
            )
            synchronization = synchronize_hap_rooms(
                self.project_room_service,
                HapRoomSynchronizationRequest(
                    rooms=tuple(room_result.rooms), mappings=(),
                    source_identity=f"{filename}#{digest}",
                    project_key=self.project_room_service.project_key,
                    source_revision=import_revision,
                ),
            )
            lifecycle_event["unresolved_source_room_ids"] = list(
                synchronization.unresolved_source_room_ids)
            lifecycle_event["synchronization_diagnostics"] = list(
                synchronization.diagnostics)
            self.room_engineering_result = current_room_result
            history.append(lifecycle_event)
            self._hap_import_lifecycle = {
                "current": lifecycle_event, "history": history,
            }
        except (TypeError, ValueError, OSError) as exc:
            # A failed re-import cannot prove that prior HAP-derived approvals
            # are still valid. Fail closed for every currently mapped room.
            reason = (
                f"HAP import revision {import_revision} could not be validated: "
                f"{type(exc).__name__}: {exc}")
            invalidated = []
            for canonical in self.project_room_service.list_all_rooms():
                mapping = (
                    self.project_room_service.relationship(canonical.room_id)
                    .get("source_mappings", {}).get("hap", {}))
                if mapping.get("status") != "confirmed":
                    continue
                self.project_room_service.invalidate_source_dependency(
                    canonical.room_id, reason=reason,
                    source_identity=f"{filename}#{digest}",
                    import_revision=import_revision, source_status="INVALID")
                invalidated.append(canonical.room_id)
            failure_event = {
                "import_revision": import_revision,
                "source_filename": filename,
                "source_sha256": digest,
                "source_identity": f"{filename}#{digest}",
                "validation_status": "error",
                "error": reason,
                "invalidated_canonical_room_ids": sorted(invalidated),
            }
            self.room_engineering_result = {
                "contract": "room-engineering/v1",
                "source_report": f"{filename}#{digest}",
                "validation_status": "error",
                "validation_messages": [f"Structured room import failed: {exc}"],
                "rooms": [],
            }
            history.append(failure_event)
            self._hap_import_lifecycle = {
                "current": failure_event, "history": history,
            }
        lifecycle = self._hap_import_lifecycle.get("current") or {}
        hap_reason = (
            f"HAP source changed to revision {import_revision}."
            if lifecycle.get("validation_status") != "error"
            else f"HAP source revision {import_revision} failed validation.")
        self._invalidate_project_dependency(
            "hap", hap_reason, source_value=lifecycle)
        if lifecycle.get("validation_status") == "error":
            self._unified_dependencies["hap"]["status"] = "INVALID"
            self._unified_dependencies["hap"]["reason"] = hap_reason
        self._mark_project_dirty()

    def _on_extract_done(self, text, result):
        self._record_hap_import(text)
        self.raw = text
        self.debug.setPlainText(text)
        self._apply_result(result)

    def _apply_imported_esp(self, value):
        self._esp_is_estimate = False
        if value is None:
            self._esp_value_origin = "MISSING"
            self.esp.blockSignals(True)
            try:
                self.esp.clear()
            finally:
                self.esp.blockSignals(False)
            if hasattr(self, "esp_source"):
                self.esp_source.blockSignals(True)
                try:
                    self.esp_source.clear()
                finally:
                    self.esp_source.blockSignals(False)
            self._esp_provenance_status = "MISSING"
            return False
        esp = float(value)
        if not math.isfinite(esp) or esp <= 0.001:
            self._esp_value_origin = "MISSING"
            self.esp.blockSignals(True)
            try:
                self.esp.clear()
            finally:
                self.esp.blockSignals(False)
            if hasattr(self, "esp_source"):
                self.esp_source.blockSignals(True)
                try:
                    self.esp_source.clear()
                finally:
                    self.esp_source.blockSignals(False)
            self._esp_provenance_status = "MISSING"
            return False
        self._esp_value_origin = "HAP_IMPORT"
        self.esp.blockSignals(True)
        try:
            self.esp.setText(f"{esp:.3f}")
        finally:
            self.esp.blockSignals(False)
        current = getattr(self, "_hap_import_lifecycle", {}).get("current") or {}
        source_filename = current.get("source_filename")
        revision = current.get("import_revision")
        if hasattr(self, "esp_source"):
            self.esp_source.blockSignals(True)
            try:
                self.esp_source.setText(
                    f"HAP report {source_filename} (import revision {revision})"
                    if source_filename else ""
                )
            finally:
                self.esp_source.blockSignals(False)
        self._esp_provenance_status = (
            "SOURCE_RECORDED" if source_filename
            else "HAP_IMPORTED_SOURCE_NOT_CAPTURED"
        )
        if hasattr(self, "p3_table"):
            self._p3_load_requirement()
        return True

    def _on_esp_input_changed(self, *_):
        self._esp_is_estimate = False
        self._esp_value_origin = "USER_ENTERED"
        self._esp_provenance_status = "USER_ENTERED_SOURCE_NOT_CAPTURED"
        if hasattr(self, "esp_source"):
            self.esp_source.blockSignals(True)
            try:
                self.esp_source.clear()
            finally:
                self.esp_source.blockSignals(False)
        self._mark_project_dirty()
        if hasattr(self, "p3_table"):
            self._p3_load_requirement()

    def _on_esp_source_changed(self, *_):
        source = self.esp_source.text().strip()
        if source:
            self._esp_provenance_status = "SOURCE_RECORDED"
        elif self.esp.text().strip() and self._esp_value_origin == "HAP_IMPORT":
            self._esp_provenance_status = "HAP_IMPORTED_SOURCE_NOT_CAPTURED"
        elif self.esp.text().strip():
            self._esp_provenance_status = "USER_ENTERED_SOURCE_NOT_CAPTURED"
        self._mark_project_dirty()
        if hasattr(self, "p3_table"):
            self._p3_load_requirement()

    def _apply_result(self, result):
        self._current_floor_area = float(
            result.get("floor_area", 0) or result.get("floor_area_ft2", 0) or 0.0
        )
        self._hap_validation_status = str(
            result.get("validation_status") or
            ("INVALID" if result.get("critical_errors") else
             "VALID_WITH_WARNINGS" if result.get("warnings") else "VALID")
        )
        self._hap_validation_issues = tuple(
            str(issue) for issue in (
                list(result.get("warnings") or []) +
                list(result.get("critical_errors") or [])
            )
        )
        self._hap_validation_warnings = tuple(
            str(issue) for issue in (result.get("warnings") or []))
        self._hap_validation_critical_errors = tuple(
            str(issue) for issue in (result.get("critical_errors") or []))
        self._hap_validation_override_reason = result.get(
            "validation_override_reason")
        b = result.get("total_btu")
        s = result.get("sensible_btu")
        c = result.get("cfm")
        h = result.get("heating_btu")
        e = result.get("esp")

        for widget, value in (
                (self.btu, b), (self.sens, s),
                (self.cfm, c), (self.heat, h)):
            widget.setText("" if value is None else f"{float(value):.0f}")
        b_num = float(b or 0.0)
        s_num = float(s or 0.0)
        c_num = float(c or 0.0)

        has_esp = self._apply_imported_esp(e)
        if has_esp:
            e = float(e)
            esp_note = f"ESP = {e:.3f} in.wg (from HAP)"
        else:
            esp_note = (
                "HAP did not specify ESP; equipment selection requires a "
                "documented system ESP."
            )

        warnings = []
        if b_num > 200000:
            warnings.append(f"Total ({b_num:,.0f}) very high")
        if c_num > 5000:
            warnings.append(f"Airflow ({c_num:,.0f}) very high")
        if s_num > b_num and s_num > 0:
            warnings.append("Sensible > Total")

        msg = (f"Loads: {b_num:,.0f} Btu/hr | {s_num:,.0f} Sensible | "
               f"{c_num:,.0f} CFM\n{esp_note}")
        validation = result.get("warnings", []) + result.get("critical_errors", [])
        if validation:
            msg += "\n" + "\n".join(validation)
        if warnings:
            msg += "\n" + " | ".join(warnings)

        self.upload.setEnabled(True)
        if hasattr(self, "manual_btn"):
            self.manual_btn.setEnabled(True)
        self.status.setText(msg)
        self.status.setStyleSheet(
            "color: #fbbf24;"
            if validation or not has_esp
            else "color: #34d399;"
        )
        self._refresh_shell()
        if hasattr(self, "p3_table"):
            self._p3_refresh_systems()
            self._p3_load_requirement()

    def ocr_fail(self, msg):
        # Re-enable BOTH action buttons: the previous code only restored
        # `upload`, which left the manual-input button permanently
        # disabled after a single OCR failure.
        self.upload.setEnabled(True)
        if hasattr(self, "manual_btn"):
            self.manual_btn.setEnabled(True)
        self.status.setText("❌ OCR error: " + msg)
        self.status.setStyleSheet("color: #fca5a5;")
        QMessageBox.warning(
            self,
            "Unable to process file",
            ui_shell.friendly_error(msg, getattr(self, "_loaded_path", "")),
        )

    # ── Ceiling void / site specs helpers ─────────────────────
    def _ceiling_params(self):
        def num(w, default=0.0):
            try:
                return float((w.text() or "").replace(",", "").strip() or default)
            except (TypeError, ValueError):
                return default

        p = {
            "void": num(self.ceiling_void, 0.0),
            "clearance": num(self.ceiling_clear, report_builder.DEFAULT_CLEARANCE_MM),
            "drain_run": num(self.drain_run, 0.0),
        }
        report_builder.set_ceiling_params(**p)  # shared with the Word reports
        return p

    def _site_for(self, prefix, model):
        """(spec, ceiling_check) for one model name; handles combos."""
        parts = report_builder.split_combo_model(model) or [(model, 1)]
        spec = report_builder.get_site_specs(self.conn, DB, prefix or "", parts[0][0])
        p = self._ceiling_params()
        ck = report_builder.check_ceiling_void(
            spec["height"], p["void"], p["clearance"], p["drain_run"]
        )
        return spec, ck

    def _start_search_worker(self, snapshot):
        worker = EquipmentSearchWorker(snapshot)
        self._search_worker = worker
        self._track_thread(worker, background=True)
        worker.result_ready.connect(
            lambda result, token=snapshot["signature"]: self._on_search_done(token, result))
        worker.error.connect(
            lambda message, token=snapshot["signature"]: self._on_search_error(token, message))
        self.status.setText("Searching equipment catalogs…")
        # This is user-visible work; LowPriority can starve SQLite calls on
        # constrained CI runners while the GUI continues processing events.
        worker.start()

    def search(self):
        # ExtractorWorker emits its parsed result before QThread.run() returns.
        # Do not open a second database worker while that thread still owns the
        # extraction lifecycle; run the latest search after its real finished
        # signal instead.
        if self.ocr is not None and self.ocr.isRunning():
            self._search_requested_after_extraction = True
            return
        try:
            b = float(self.btu.text().replace(",", "") or 0)
            s = float(self.sens.text().replace(",", "") or 0)
            c = float(self.cfm.text().replace(",", "") or 0)
            esp = float(self.esp.text().replace(",", "") or 0)
            h = float(self.heat.text().replace(",", "") or 0)
        except (TypeError, ValueError):
            self.status.setText("❌ Enter valid numeric values.")
            return

        if (getattr(self, "_hap_validation_status", "VALID") == "INVALID"
                and not getattr(self, "_hap_validation_override_reason", None)):
            self._last_search_blocked = True
            self._last_render = None
            self._results_signature = None
            self.table.clearContents()
            self.table.setRowCount(0)
            self.export.setEnabled(False)
            detail = "; ".join(getattr(self, "_hap_validation_issues", ()))
            self.status.setText(
                "HAP import is INVALID; equipment selection is blocked until "
                "the data is corrected or explicitly overridden. " + detail
            )
            self.status.setStyleSheet("color: #fca5a5;")
            return
        self._last_search_blocked = False

        if b <= 0 and c <= 0:
            self._last_render = None
            self._results_signature = None
            ui_shell.refresh_stale_banner(self)
            self.table.clearContents()
            self.table.setRowCount(0)
            self.export.setEnabled(False)
            self.summary.setText("Waiting for valid HAP load and airflow values.")
            return

        if (
            esp <= 0.001
            or getattr(self, "_esp_is_estimate", False)
            or not self.esp_source.text().strip()
        ):
            self._last_search_blocked = True
            self._last_render = None
            self._results_signature = None
            ui_shell.refresh_stale_banner(self)
            self.table.clearContents()
            self.table.setRowCount(0)
            self.export.setEnabled(False)
            self.summary.setText("Equipment selection requires a documented ESP.")
            if getattr(self, "_esp_is_estimate", False):
                reason = (
                    "The ESP calculator value is preliminary; enter a documented "
                    "system ESP before searching."
                )
            elif esp > 0.001 and not self.esp_source.text().strip():
                reason = (
                    "A source/reference for the entered ESP is required before "
                    "equipment selection."
                )
            else:
                reason = (
                    "ESP is unavailable. Enter a documented system ESP before "
                    "searching; no default was applied."
                )
            self.status.setText(reason)
            self.status.setStyleSheet("color: #fbbf24;")
            return

        reqb = b * (1 + self.capm.value() / 100)
        reqs = s * (1 + self.safm.value() / 100) if s > 0 else 0
        reqc = c * (1 + self.afm.value() / 100)
        outdoor = int(self.outdoor_temp.currentText())
        fan_pref = self.fan_speed.currentText()
        phase_filter = self.phase.currentText()
        max_sound = float(self.max_sound.text() or 0)

        db_outdoor = (
            35
            if outdoor <= 35
            else (43 if outdoor <= 43 else (46 if outdoor <= 46 else 52))
        )

        family_label = self.catalog_family.currentText()
        prefixes = next((p for lbl, p in self.CATALOGS if lbl == family_label), None)
        if prefixes is None:  # 'Both Catalogs'
            active = [(lbl, p) for lbl, p in self.CATALOGS if p is not None]
        else:
            active = [(family_label, prefixes)]

        ceiling = self._ceiling_params()
        self._search_generation += 1
        generation = self._search_generation
        snapshot = {
            "active": active,
            "request": {
                "required_capacity": reqb,
                "required_sensible_capacity": reqs,
                "required_airflow": reqc,
                "required_esp": esp,
                "required_esp_source_reference": self.esp_source.text().strip(),
                "required_esp_source_kind": self._esp_value_origin,
                "heating_load": h,
                "fan_speed": fan_pref,
                "phase_filter": phase_filter,
                "outdoor_db_c": db_outdoor,
                "max_sound_dba": max_sound,
                "capacity_margin_percent": self.capm.value(),
                "ceiling_void_mm": ceiling["void"],
                "ceiling_clearance_mm": ceiling["clearance"],
                "drain_run_mm": ceiling["drain_run"],
                "enforce_ceiling": self.ceiling_enforce.isChecked(),
            },
            "display": (reqb, reqs, reqc, esp, fan_pref, outdoor),
            "best_only": self.best_match_only.isChecked(),
            "signature": generation,
        }
        previous = self._search_worker
        if previous is not None and previous.isRunning():
            previous.requestInterruption()
            self._pending_search_snapshot = snapshot
            self.status.setText("Searching equipment catalogs…")
            return
        self._start_search_worker(snapshot)

    def _on_search_done(self, generation, result):
        if generation != self._search_generation or self._shutdown_requested:
            return
        rows = result["rows"]
        reqb, reqs, reqc, esp, fan_pref, outdoor = result["display"]
        self.render(rows, reqb, reqs, reqc, esp, fan_pref, outdoor,
                    result["best_only"])
        if result["warnings"]:
            self.status.setText("; ".join(result["warnings"]))
            self.status.setStyleSheet("color: #fbbf24;")
        if self.cart:
            self._render_cart()

    def _on_search_error(self, generation, message):
        if generation != self._search_generation or self._shutdown_requested:
            return
        self.status.setText(f"❌ Equipment search failed: {message}")
        self.status.setStyleSheet("color: #fca5a5;")

    def _search_family(
        self,
        prefix,
        catalog_label,
        reqb,
        reqs,
        reqc,
        esp,
        h,
        fan_pref,
        phase_filter,
        db_outdoor,
        max_sound,
        *,
        esp_source_reference=None,
        esp_source_kind=None,
    ):
        """Compatibility adapter returning the legacy UI row tuples."""
        ceiling = self._ceiling_params()
        request = EquipmentSelectionRequest(
            catalog_label=catalog_label,
            catalog_prefix=prefix,
            required_capacity=reqb,
            required_sensible_capacity=reqs,
            required_airflow=reqc,
            required_esp=esp,
            required_esp_source_reference=esp_source_reference,
            required_esp_source_kind=esp_source_kind,
            heating_load=h,
            fan_speed=fan_pref,
            phase_filter=phase_filter,
            outdoor_db_c=db_outdoor,
            max_sound_dba=max_sound,
            capacity_margin_percent=self.capm.value(),
            ceiling_void_mm=ceiling["void"],
            ceiling_clearance_mm=ceiling["clearance"],
            drain_run_mm=ceiling["drain_run"],
            enforce_ceiling=self.ceiling_enforce.isChecked(),
        )
        return [result.to_legacy_row() for result in self.selection_engine.select(request)]

    # Results-table sorting: column -> (index in the result row tuple, kind).
    # Sorting is done on the row data (not the cell text) so "1,234" sorts
    # numerically and the row index <-> data mapping used elsewhere is kept.
    RESULT_SORT_COLS = {
        1: (16, "text"), 2: (2, "text"), 3: (3, "num"), 4: (4, "num"),
        5: (5, "num"), 6: (14, "num"), 7: (17, "num"), 8: (6, "num"),
        9: (12, "num"),
    }
    RESULT_SORT_FIRST_DESC = {7}  # EER: best (highest) first

    def _sorted_for_display(self, rows):
        col, desc = getattr(self, "_result_sort", (-1, False))
        spec = self.RESULT_SORT_COLS.get(col)
        if spec is None:
            return rows
        idx, kind = spec
        if kind == "num":
            present = [r for r in rows if r[idx]]
            missing = [r for r in rows if not r[idx]]
            present.sort(key=lambda r: float(r[idx]), reverse=desc)
        else:
            present = [r for r in rows if r[idx]]
            missing = [r for r in rows if not r[idx]]
            present.sort(key=lambda r: str(r[idx]).lower(), reverse=desc)
        return present + missing  # missing values ("—") always last

    def _on_result_header_clicked(self, col):
        """Click: default direction, click again: reverse, third click: reset."""
        if col not in self.RESULT_SORT_COLS:
            return
        cur, desc = getattr(self, "_result_sort", (-1, False))
        if cur != col:
            new = (col, col in self.RESULT_SORT_FIRST_DESC)
        elif desc == (col in self.RESULT_SORT_FIRST_DESC):
            new = (col, not desc)
        else:
            new = (-1, False)
        self._result_sort = new
        last = getattr(self, "_last_render", None)
        if not last:
            self._update_sort_indicator()
            return
        keep = None
        if 0 <= getattr(self, "selected_row", -1) < self.table.rowCount():
            m, c = self.table.item(self.selected_row, 2), self.table.item(
                self.selected_row, 1)
            keep = (m.text(), c.text()) if m and c else None
        self.render(*last)
        if keep:
            for r in range(self.table.rowCount()):
                m, c = self.table.item(r, 2), self.table.item(r, 1)
                if m and c and (m.text(), c.text()) == keep:
                    self.table.selectRow(r)
                    break

    def _update_sort_indicator(self):
        col, desc = getattr(self, "_result_sort", (-1, False))
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(col >= 0)
        header.setSortIndicator(
            col, Qt.DescendingOrder if desc else Qt.AscendingOrder)

    def render(self, rows, reqb, reqs, reqc, esp, fan_pref, outdoor, best_only=False):
        self._last_render = (
            rows, reqb, reqs, reqc, esp, fan_pref, outdoor, best_only)
        headers = [
            "Status",
            "Catalog",
            "System Model",
            "Class",
            "Cooling (Btu/hr)",
            "Sensible (Btu/hr)",
            "Heating (Btu/hr)",
            "EER",
            "Airflow (CFM)",
            "Sound dB(A)",
            "Power Supply",
            "Indoor Unit",
            "Outdoor Unit",
            "Indoor Dims",
            "Outdoor Dims",
            "Fan Speed",
            "Decision Reason",
        ] + report_builder.SPEC_HEADERS

        # Total suitable count is computed on the FULL list, before any filtering,
        # so the summary line always reflects reality even in Best-Match mode.
        total_suitable = sum(1 for r in rows if r[0])

        # rows is already sorted: all SUITABLE rows first, nearest-fit first
        # (see the sort key in search()). So rows[0] is the best match, if any.
        best_model_name = rows[0][2] if (rows and rows[0][0]) else None

        display_rows = rows
        if best_only:
            display_rows = [rows[0]] if best_model_name else []
        display_rows = self._sorted_for_display(display_rows)

        self.table.setRowCount(len(display_rows))
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self._update_sort_indicator()

        for i, row in enumerate(display_rows):
            (
                ok,
                _score,
                model,
                klass,
                cap,
                sens,
                flow,
                power,
                indoor,
                outdoor_model,
                indoor_dims,
                outdoor_dims,
                sound,
                fan,
                heat_cap,
                reason,
                catalog_label,
                eer,
            ) = row[:18]
            airflow_metadata = row[18] if len(row) > 18 else None

            is_best = ok and (model == best_model_name)
            status_text = (
                "⭐ BEST MATCH" if is_best else ("SUITABLE" if ok else "NOT SUITABLE")
            )

            vals = [
                status_text,
                catalog_label,
                model,
                f"{klass:g}K",
                f"{cap:,.0f}",
                f"{sens:,.0f}" if sens else "—",
                f"{heat_cap:,.0f}" if heat_cap else "—",
                f"{eer:.2f}" if eer else "—",
                f"{flow:,.0f}" if flow else "—",
                f"{sound:.1f}" if sound else "—",
                power,
                indoor,
                outdoor_model,
                indoor_dims,
                outdoor_dims,
                fan,
                reason,
            ]
            _pref = (
                next((p for lbl, p in self.CATALOGS if lbl == catalog_label), "") or ""
            )
            _spec, _ck = self._site_for(_pref, model)
            vals += report_builder.spec_cells(_spec, _ck)
            for j, val in enumerate(vals):
                cell = QTableWidgetItem(str(val))
                cell.setTextAlignment(Qt.AlignCenter)
                if j == 0 and airflow_metadata is not None:
                    cell.setData(Qt.UserRole, airflow_metadata)
                if is_best:
                    color = "#fbbf24"  # gold — best/nearest fit
                elif ok:
                    color = "#34d399"  # green — suitable
                else:
                    color = "#fca5a5"  # red — not suitable
                if j == len(vals) - 1:  # Ceiling Void Check column
                    color = {
                        "error": "#f87171",
                        "warn": "#fbbf24",
                        "ok": "#34d399",
                    }.get(_ck["level"], "#9ca3af")
                cell.setForeground(QBrush(QColor(color)))
                if (
                    j >= len(vals) - len(report_builder.SPEC_HEADERS)
                    and j != len(vals) - 1
                    and val == "—"
                ):
                    cell.setForeground(QBrush(QColor("#9ca3af")))
                self.table.setItem(i, j, cell)

        self.table.resizeRowsToContents()
        self.export.setEnabled(bool(display_rows))
        if hasattr(self, "add_best_btn"):
            any_ok = any(r[0] for r in display_rows)
            self.add_best_btn.setEnabled(bool(display_rows) and any_ok)

        mode_note = " | Mode: ⭐ Best Match Only" if best_only else ""
        if best_only and not best_model_name:
            mode_note = " | Mode: ⭐ Best Match Only — no suitable unit found"

        self.summary.setText(
            f"✅ {total_suitable} suitable model(s) | "
            f"Required: {reqb:,.0f} Total | {reqs:,.0f} Sensible | "
            f"{reqc:,.0f} CFM | ESP: {esp:.3f} in.wg | "
            f"Outdoor: {outdoor}°C | Fan: {fan_pref}{mode_note}"
        )
        self._results_signature = ui_shell.input_signature(self)
        ui_shell.refresh_stale_banner(self)
        self._refresh_shell()

    def _on_row_selected(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            self.selected_row = -1
            self.selected_label.setText(
                "ℹ️  Click a row to select a model for the report"
            )
            self.selected_label.setStyleSheet(
                "color: #9ca3af; padding: 6px; font-style: italic;"
            )
            if hasattr(self, "add_to_cart_btn"):
                self.add_to_cart_btn.setEnabled(False)
            return
        self.selected_row = rows[0].row()
        model = self.table.item(self.selected_row, 2).text()
        status = self.table.item(self.selected_row, 0).text()
        color = (
            "#fbbf24"
            if status == "⭐ BEST MATCH"
            else ("#34d399" if status == "SUITABLE" else "#fca5a5")
        )
        self.selected_label.setText("✅ Selected: " + model + " (" + status + ")")
        self.selected_label.setStyleSheet(
            "color: " + color + "; font-weight: bold; padding: 6px;"
        )
        if hasattr(self, "add_to_cart_btn"):
            self.add_to_cart_btn.setEnabled(True)

    def export_report(self):
        fmt = self.export_format.currentText()

        # ═══ Word: detailed report for SELECTED model ONLY ═══
        if fmt.startswith("Word"):
            if self.selected_row < 0:
                QMessageBox.warning(
                    self,
                    "No Selection",
                    "Click on a row in the table to select a model, "
                    "then click Export again.",
                )
                return
            model_name = self.table.item(self.selected_row, 2).text()
            catalog_label = self.table.item(self.selected_row, 1).text()
            table_prefix = (
                next((p for lbl, p in self.CATALOGS if lbl == catalog_label), "") or ""
            )
            status = self.table.item(self.selected_row, 0).text()
            if status == "NOT SUITABLE":
                reply = QMessageBox.question(
                    self,
                    "Not Suitable",
                    "The selected model is NOT SUITABLE for the load."
                    + chr(10)
                    + "Generate report anyway?",
                    QMessageBox.Yes | QMessageBox.No,
                )
                if reply != QMessageBox.Yes:
                    return
            path, _ = QFileDialog.getSaveFileName(
                self,
                "Save Detailed Report",
                "selection_report_" + model_name + ".docx",
                "Word Files (*.docx)",
            )
            if not path:
                return
            try:

                def _num(s):
                    try:
                        return float((s or "").replace(",", "").strip() or 0)
                    except ValueError:
                        return 0.0

                total = _num(self.btu.text())
                sens = _num(self.sens.text())
                cfm = _num(self.cfm.text())
                esp = _num(self.esp.text())
                heat = _num(self.heat.text())
                outdoor = int(self.outdoor_temp.currentText())
                fan = self.fan_speed.currentText()
                if fan == "Any":
                    fan = "High"
                dc = {
                    "total_btu": total,
                    "sensible_btu": sens,
                    "cfm": cfm,
                    "required_cfm": cfm,
                    "design_cfm": cfm,
                    "available_unit_cfm": (
                        (self.table.item(self.selected_row, 0).data(Qt.UserRole)
                         or {}).get("airflow_cfm")
                        if self.table.item(self.selected_row, 0) else None),
                    "airflow_provenance": (
                        (self.table.item(self.selected_row, 0).data(Qt.UserRole)
                         or {}).get("airflow_provenance", "unknown_unverified")
                        if self.table.item(self.selected_row, 0)
                        else "unknown_unverified"),
                    "available_unit_cfm_status": (
                        (self.table.item(self.selected_row, 0).data(Qt.UserRole)
                         or {}).get("airflow_provenance", "unknown_unverified")
                        if self.table.item(self.selected_row, 0)
                        else "unknown_unverified"),
                    "airflow_source": (
                        (self.table.item(self.selected_row, 0).data(Qt.UserRole)
                         or {}).get("airflow_source", "not recorded")
                        if self.table.item(self.selected_row, 0)
                        else "not recorded"),
                    "airflow_esp_inwg": (
                        (self.table.item(self.selected_row, 0).data(Qt.UserRole)
                         or {}).get("airflow_esp_inwg")
                        if self.table.item(self.selected_row, 0) else None),
                    "esp": esp,
                    "required_esp_inwg": esp if esp > 0 else None,
                    "esp_source_reference": self.esp_source.text().strip(),
                    "esp_source_kind": self._esp_value_origin,
                    "required_esp_provenance": {
                        "status": (
                            "SOURCE_RECORDED"
                            if esp > 0
                            and self.esp_source.text().strip()
                            and self._esp_value_origin in {"HAP_IMPORT", "USER_ENTERED"}
                            else "SOURCE_NOT_CAPTURED"
                        ),
                        "value_inwg": esp if esp > 0 else None,
                        "source_reference": self.esp_source.text().strip() or None,
                        "source_kind": self._esp_value_origin,
                    },
                    "available_esp_provenance": {
                        "status": (
                            (self.table.item(self.selected_row, 0).data(Qt.UserRole)
                             or {}).get(
                                "airflow_provenance", "unknown_unverified"
                            )
                            if self.table.item(self.selected_row, 0)
                            else "unknown_unverified"
                        ),
                        "source_reference": (
                            (self.table.item(self.selected_row, 0).data(Qt.UserRole)
                             or {}).get("airflow_source", "not recorded")
                            if self.table.item(self.selected_row, 0)
                            else "not recorded"
                        ),
                        "value_inwg": (
                            (self.table.item(self.selected_row, 0).data(Qt.UserRole)
                             or {}).get("airflow_esp_inwg")
                            if self.table.item(self.selected_row, 0)
                            else None
                        ),
                    },
                    "heating_btu": heat,
                    "outdoor_db": outdoor,
                    "fan_speed": fan,
                }
                ok, msg = generate_detailed_report(
                    DB,
                    model_name,
                    dc,
                    path,
                    project_name="HVAC Selection",
                    prepared_by="Engineering Dept.",
                    table_prefix=table_prefix,
                )
                if ok:
                    self.status.setText("✅ " + msg)
                    self.status.setStyleSheet("color: #34d399;")
                else:
                    QMessageBox.critical(self, "Error", msg)
            except (OSError, ValueError, TypeError, KeyError, IndexError,
                    RuntimeError, sqlite3.Error, ImportError) as exc:
                logging.getLogger(__name__).exception("Detailed report generation failed")
                QMessageBox.critical(self, "Export Error", str(exc))
            return

        # ═══ All other formats: every row of the results table ═══
        ext, filt = FORMATS.get(fmt, ("csv", "All Files (*.*)"))
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Results", "equipment_selection." + ext, filt
        )
        if not path:
            return

        headers = [
            self.table.horizontalHeaderItem(i).text()
            for i in range(self.table.columnCount())
        ]
        rows = []
        for r in range(self.table.rowCount()):
            rows.append(
                [
                    self.table.item(r, c).text() if self.table.item(r, c) else ""
                    for c in range(self.table.columnCount())
                ]
            )
        summary = self.summary.text()
        try:
            export_table(path, ext, headers, rows, summary)
            self.status.setText("Exported: " + path)
            self.status.setStyleSheet("color: #34d399;")
        except ImportError:
            QMessageBox.critical(
                self, "Missing Library", "Install: pip install openpyxl"
            )
        except (OSError, ValueError, TypeError, KeyError, csv.Error,
                RuntimeError) as exc:
            logging.getLogger(__name__).exception("Table export failed")
            QMessageBox.critical(self, "Export Error", str(exc))

    # ═══════════════════════════════════════════════════════════
    #  [NEW]  Selection Cart  —  purely additive
    # ═══════════════════════════════════════════════════════════

    def _cart_next_name(self):
        """Suggest a default name: current batch system, else 'System NN'."""
        if self.systems and 0 <= self._current_system_idx < len(self.systems):
            return self.systems[self._current_system_idx]["name"]
        self._auto_system_n += 1
        return f"System {self._auto_system_n:02d}"

    def _replace_cart_record(self, name, replacement):
        """Replace the equipment snapshot while preserving design state."""
        cart = getattr(self, "cart", None)
        if not isinstance(cart, dict):
            raise AttributeError("cart dictionary is required to replace a cart record.")
        previous = cart.get(name)
        if not isinstance(previous, dict):
            previous = {}
        equipment_fields = {
            "system", "model", "catalog", "table_prefix", "class_kbtu",
            "rated_capacity", "indoor_model", "outdoor_model", "indoor_dims",
            "outdoor_dims", "power_supply", "heating_btu", "sound_dba", "eer",
            "total_btu", "sensible_btu", "cfm", "required_cfm", "design_cfm",
            "room_required_airflow_cfm", "room_design_airflow_cfm",
            "available_unit_cfm", "equipment_airflow_cfm", "diffuser_design_airflow_cfm",
            "equipment_served_systems", "available_unit_cfm_status", "airflow_source",
            "airflow_provenance", "airflow_esp_inwg", "requested_esp_inwg",
            "fan_speed_resolved", "selected_units", "esp", "outdoor", "fan",
            "status", "combined_sens", "combined_cfm", "units", "floor_area_ft2",
        }
        preserved = {key: value for key, value in previous.items()
                     if key not in equipment_fields}
        preserved.update(replacement)
        cart[name] = preserved
        changed = {
            key: replacement[key] for key in replacement
            if previous.get(key) != replacement[key]
        }
        if changed:
            reason = "Equipment selection changed."
            invalidate = getattr(self, "_invalidate_project_dependency", None)
            if callable(invalidate) and (
                    not isinstance(self, App) or hasattr(self, "_unified_dependencies")):
                invalidate(
                    "equipment", reason,
                    source_value={"system_id": str(name), "values": changed})
            room_data = previous.get("cad_room_data")
            if not isinstance(room_data, dict):
                room_data = {}
            room_id = (room_data.get("canonical_room_id")
                       or previous.get("canonical_room_id"))
            room_service = getattr(self, "project_room_service", None)
            if room_id and room_service is not None and room_service.get(name, room_id):
                current = room_service.dependency_state(room_id)["equipment"]
                revision = int(current["revision"]) + 1
                room_service.record_dependency(
                    room_id, "equipment", revision=revision,
                    input_value=changed, result_value=replacement)
                room_service.invalidate_dependencies(
                    room_id, source="equipment", source_revision=revision,
                    reason=reason)
        return preserved

    def _add_to_selection(self):
        """Snapshot the currently selected row + current design conditions."""
        if self.selected_row < 0:
            QMessageBox.information(
                self,
                "No Selection",
                "Click a row in the Results table first, then click "
                "“Add to Selection”.",
            )
            return

        def _num(widget):
            try:
                return float((widget.text() or "").replace(",", "").strip() or 0)
            except (TypeError, ValueError):
                return 0.0

        def _cell(col, default=""):
            it = self.table.item(self.selected_row, col)
            return it.text() if it else default

        # Column indexes match the updated results table:
        # 0 Status | 1 Catalog | 2 Model | 3 Class | 4 Cooling | 5 Sens
        # 6 Heating | 7 EER | 8 Airflow | 9 Sound | 10 Power Supply
        # 11 Indoor Unit | 12 Outdoor Unit | 13 Indoor Dims | 14 Outdoor Dims
        # 15 Fan | 16 Decision Reason
        model_name = _cell(2)
        catalog_label = _cell(1)
        status = _cell(0)
        klass_text = _cell(3)
        indoor_model = _cell(11)
        outdoor_model = _cell(12)
        indoor_dims = _cell(13)
        outdoor_dims = _cell(14)
        power_supply = _cell(10)
        reason = _cell(16)

        try:
            rated_cap = float(_cell(4).replace(",", "") or 0)
        except (TypeError, ValueError):
            rated_cap = 0.0
        try:
            heating_cap = float(_cell(6).replace(",", "").replace("—", "0") or 0)
        except (TypeError, ValueError):
            heating_cap = 0.0
        try:
            sound_dba = float(_cell(9).replace("—", "0") or 0)
        except (TypeError, ValueError):
            sound_dba = 0.0
        try:
            eer = float(_cell(7).replace("—", "0") or 0)
        except (TypeError, ValueError):
            eer = 0.0

        table_prefix = (
            next((p for lbl, p in self.CATALOGS if lbl == catalog_label), "") or ""
        )
        airflow_metadata = (
            self.table.item(self.selected_row, 0).data(Qt.UserRole)
            if self.table.item(self.selected_row, 0) else None)
        airflow_metadata = dict(airflow_metadata or {})
        available_unit_cfm = airflow_metadata.get("airflow_cfm")
        airflow_status = (
            airflow_metadata.get("airflow_provenance")
            if available_unit_cfm is not None else "unknown_unverified")
        airflow_status = airflow_status or "unknown_unverified"

        try:
            klass = float(klass_text.replace("K", "").strip())
        except (TypeError, ValueError):
            klass = 0.0

        # ── [NEW] Warn before adding a NOT SUITABLE row ──
        if status == "NOT SUITABLE":
            reply = QMessageBox.question(
                self,
                "Not Suitable",
                f"The model “{model_name}” is NOT SUITABLE for this load.\n\n"
                f"Reason: {reason or '(no details)'}\n\n"
                f"Add it to the cart anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        # Ask for the system name
        default_name = self._cart_next_name()
        name, ok = QInputDialog.getText(
            self, "Add to Selection", "System / Zone name:", text=default_name
        )
        if not ok or not name.strip():
            # Only roll back the auto-counter when we actually incremented it
            if not (self.systems and 0 <= self._current_system_idx < len(self.systems)):
                self._auto_system_n = max(0, self._auto_system_n - 1)
            return
        name = name.strip()

        replaced = name in self.cart

        self._replace_cart_record(name, {
            "system": name,
            "model": model_name,
            "catalog": catalog_label,
            "table_prefix": table_prefix,
            "class_kbtu": klass,
            "rated_capacity": rated_cap,
            "indoor_model": indoor_model,
            "outdoor_model": outdoor_model,
            "indoor_dims": indoor_dims,
            "outdoor_dims": outdoor_dims,
            "power_supply": power_supply,
            "heating_btu": heating_cap,
            "sound_dba": sound_dba,
            "eer": eer,
            "total_btu": _num(self.btu),
            "sensible_btu": _num(self.sens),
            "cfm": _num(self.cfm),
            "required_cfm": _num(self.cfm),
            "design_cfm": _num(self.cfm),
            "room_required_airflow_cfm": _num(self.cfm),
            "room_design_airflow_cfm": _num(self.cfm),
            "available_unit_cfm": available_unit_cfm,
            "equipment_airflow_cfm": available_unit_cfm,
            "catalog_airflow_cfm": available_unit_cfm,
            "selected_operating_airflow_cfm": available_unit_cfm,
            "airflow_unit": "CFM",
            "diffuser_design_airflow_cfm": None,
            "selection_confirmed": False,
            "equipment_confirmation_status": "unconfirmed",
            "confirmed_selection_id": None,
            "equipment_served_systems": [name],
            "available_unit_cfm_status": airflow_status,
            "airflow_source": airflow_metadata.get(
                "airflow_source", "airflow point provenance unavailable"),
            "airflow_provenance": airflow_metadata.get(
                "airflow_provenance", "unknown_unverified"),
            "airflow_esp_inwg": airflow_metadata.get("airflow_esp_inwg"),
            "requested_esp_inwg": airflow_metadata.get(
                "requested_esp_inwg", _num(self.esp)),
            "fan_speed_resolved": airflow_metadata.get(
                "fan_speed_resolved"),
            "selected_units": [{
                **airflow_metadata,
                "qty": 1,
            }] if airflow_metadata else [],
            "esp": _num(self.esp),
            "outdoor": int(self.outdoor_temp.currentText()),
            "fan": self.fan_speed.currentText(),
            "status": status,
            "floor_area_ft2": (
                self.systems[self._current_system_idx].get("floor_area_ft2", 0.0)
                if (self.systems and 0 <= self._current_system_idx < len(self.systems))
                else getattr(self, "_current_floor_area", 0.0)
            ),
        })
        self._mark_project_dirty()

        self._render_cart()
        verb = "Updated" if replaced else "Added"
        self.status.setText(
            f"🛒  {verb}: {model_name} → {name}  ({len(self.cart)} item(s) in cart)"
        )
        self.status.setStyleSheet("color: #a78bfa;")

        # ── Batch mode: mark this system as Added, maybe auto-advance ──
        if self.systems and 0 <= self._current_system_idx < len(self.systems):
            cur = self.systems[self._current_system_idx]
            cur["status"] = "Added"
            cur["model"] = model_name
            self._render_systems_table()
            if hasattr(self, "auto_advance_cb") and self.auto_advance_cb.isChecked():
                self._go_to_next_pending()

    # ═══════════════════════════════════════════════════════════
    #  Combine several units (parallel) to cover one system load
    # ═══════════════════════════════════════════════════════════
    def _unit_from_row(self, r):
        def cell(c):
            it = self.table.item(r, c)
            return it.text() if it else ""

        n = ui_shell._num
        catalog = cell(1)
        airflow_metadata = (
            self.table.item(r, 0).data(Qt.UserRole)
            if self.table.item(r, 0) else None)
        airflow_metadata = dict(airflow_metadata or {})
        airflow_cfm = airflow_metadata.get("airflow_cfm")
        return {
            "status": cell(0),
            "catalog": catalog,
            "model": cell(2),
            "klass": n(cell(3).replace("K", "")),
            "cap": n(cell(4)),
            "sens": n(cell(5)),
            "heat": n(cell(6)),
            "eer": n(cell(7)),
            "flow": float(airflow_cfm) if airflow_cfm is not None else 0.0,
            "sound": n(cell(9)),
            "power": cell(10),
            "indoor": cell(11),
            "outdoor_unit": cell(12),
            "dims": cell(13),
            "outdoor_dims": cell(14),
            "table_prefix": next((p for lbl, p in self.CATALOGS if lbl == catalog), "")
            or "",
            **airflow_metadata,
        }

    def _combine_units(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            QMessageBox.information(
                self,
                "Combine Units",
                "Select one row (for 2× the same model) or Ctrl+click "
                "several rows, then press “Combine Units…”.",
            )
            return
        units = [self._unit_from_row(r) for r in rows]
        req = {
            "total": ui_shell._num(self.btu.text()) * (1 + self.capm.value() / 100),
            "sens": ui_shell._num(self.sens.text()) * (1 + self.safm.value() / 100),
            "cfm": ui_shell._num(self.cfm.text()) * (1 + self.afm.value() / 100),
        }
        dlg = ui_shell.CombineUnitsDialog(self, units, req)
        if dlg.exec():
            self._add_combo_to_selection(dlg.result_units(), dlg.totals(), dlg.all_ok)

    def _add_combo_to_selection(self, units, tot, covers):
        import math

        from airflow_utils import combine_selected_unit_airflow

        def _num(widget):
            try:
                return float((widget.text() or "").replace(",", "").strip() or 0)
            except (TypeError, ValueError):
                return 0.0

        def uniq(seq):
            return list(dict.fromkeys(x for x in seq if x))

        def label(key):
            return " + ".join(
                (f"{u['qty']}× " if u["qty"] > 1 else "") + u[key] for u in units
            )

        default_name = self._cart_next_name()
        name, ok = QInputDialog.getText(
            self, "Add to Selection", "System / Zone name:", text=default_name
        )
        if not ok or not name.strip():
            if not (self.systems and 0 <= self._current_system_idx < len(self.systems)):
                self._auto_system_n = max(0, self._auto_system_n - 1)
            return
        name = name.strip()

        # Effective EER so the existing energy formula (cap / EER) stays valid
        power_kw = sum(
            u["qty"] * u["cap"] / u["eer"] / 1000.0 for u in units if u["eer"] > 0
        )
        eer_eff = (tot["cap"] / (power_kw * 1000.0)) if power_kw > 0 else 0.0
        # Sound: energetic (logarithmic) sum of all units
        sound_lin = sum(
            u["qty"] * 10 ** (u["sound"] / 10.0) for u in units if u["sound"] > 0
        )
        sound = 10 * math.log10(sound_lin) if sound_lin > 0 else 0.0

        replaced = name in self.cart
        model_label = label("model")
        combined_airflow = combine_selected_unit_airflow(units)
        self._replace_cart_record(name, {
            "system": name,
            "model": model_label,
            "catalog": " + ".join(uniq(u["catalog"] for u in units)),
            "table_prefix": units[0]["table_prefix"],
            "class_kbtu": sum(u["qty"] * u["klass"] for u in units),
            "rated_capacity": tot["cap"],
            "indoor_model": label("indoor"),
            "outdoor_model": label("outdoor_unit"),
            "indoor_dims": " | ".join(uniq(u["dims"] for u in units)),
            "outdoor_dims": " | ".join(uniq(u["outdoor_dims"] for u in units)),
            "power_supply": " / ".join(uniq(u["power"] for u in units)),
            "heating_btu": sum(u["qty"] * u["heat"] for u in units),
            "sound_dba": sound,
            "eer": eer_eff,
            "total_btu": _num(self.btu),
            "sensible_btu": _num(self.sens),
            "cfm": _num(self.cfm),
            "required_cfm": _num(self.cfm),
            "design_cfm": _num(self.cfm),
            "room_required_airflow_cfm": _num(self.cfm),
            "room_design_airflow_cfm": _num(self.cfm),
            "available_unit_cfm": combined_airflow["available_unit_cfm"],
            "equipment_airflow_cfm": combined_airflow["available_unit_cfm"],
            "catalog_airflow_cfm": combined_airflow["available_unit_cfm"],
            "selected_operating_airflow_cfm": combined_airflow["available_unit_cfm"],
            "airflow_unit": "CFM",
            "diffuser_design_airflow_cfm": None,
            "selection_confirmed": False,
            "equipment_confirmation_status": "unconfirmed",
            "confirmed_selection_id": None,
            "equipment_served_systems": [name],
            "available_unit_cfm_status": combined_airflow["status"],
            "airflow_source": "combined selected catalog airflow points",
            "airflow_provenance": combined_airflow["status"],
            "airflow_esp_inwg": (
                units[0].get("airflow_esp_inwg") if units else None),
            "requested_esp_inwg": _num(self.esp),
            "fan_speed_resolved": (
                units[0].get("fan_speed_resolved") if units else None),
            "esp": _num(self.esp),
            "outdoor": int(self.outdoor_temp.currentText()),
            "fan": self.fan_speed.currentText(),
            "status": "SUITABLE (combined)" if covers else "NOT SUITABLE (combined)",
            "combined_sens": tot["sens"],
            "combined_cfm": tot["flow"],
            "units": [dict(u) for u in units],
            "floor_area_ft2": (
                self.systems[self._current_system_idx].get("floor_area_ft2", 0.0)
                if (self.systems and 0 <= self._current_system_idx < len(self.systems))
                else getattr(self, "_current_floor_area", 0.0)
            ),
        })
        self._mark_project_dirty()

        self._render_cart()
        self.status.setText(
            f"🛒  {'Updated' if replaced else 'Added'} combination: {model_label} → {name}  "
            f"({len(self.cart)} item(s) in cart)"
        )
        self.status.setStyleSheet("color: #a78bfa;")

        if self.systems and 0 <= self._current_system_idx < len(self.systems):
            cur = self.systems[self._current_system_idx]
            cur["status"] = "Added"
            cur["model"] = model_label
            self._render_systems_table()
            if hasattr(self, "auto_advance_cb") and self.auto_advance_cb.isChecked():
                self._go_to_next_pending()

    def _add_best_match(self):
        """Pick the first SUITABLE row automatically and add it to the cart."""
        if self.table.rowCount() == 0:
            QMessageBox.information(self, "No Results", "Run a search first.")
            return

        target = -1
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item and item.text() in ("⭐ BEST MATCH", "SUITABLE"):
                target = r
                break

        if target < 0:
            QMessageBox.information(
                self,
                "No Suitable Model",
                "The current results contain no SUITABLE model.\n"
                "Relax the margins or change the design conditions.",
            )
            return

        # Select the target row, then reuse the normal add path
        self.table.clearSelection()
        self.table.selectRow(target)
        # Ensure selected_row is set even if the signal didn't fire yet
        self.selected_row = target
        self._add_to_selection()

    def _cart_site_cells(self, item):
        """8 site-spec cells (SPEC_HEADERS order) for a cart item.
        Combined items list each distinct unit, separated by ' | '."""
        units = item.get("units")
        if units:
            pairs = [(u["model"], u.get("table_prefix", ""), u["qty"]) for u in units]
        else:
            pairs = [(item["model"], item.get("table_prefix", ""), 1)]
        cols = [[] for _ in report_builder.SPEC_HEADERS]
        for model, pref, _qty in pairs:
            spec, ck = self._site_for(pref, model)
            for i, c in enumerate(report_builder.spec_cells(spec, ck)):
                cols[i].append(c)
        out = []
        for col in cols:
            uniq = list(dict.fromkeys(col))
            out.append(" | ".join(uniq))
        return out

    def _render_cart(self):
        """Rebuild the cart table from self.cart (with energy columns)."""
        if not hasattr(self, "cart_table"):
            return
        hours, tariff, currency = self._energy_params()

        headers = [
            "System",
            "Catalog",
            "Model",
            "Rated (kBTU)",
            "Indoor Unit",
            "Outdoor Unit",
            "Indoor Dims",
            "Outdoor Dims",
            "Required Total (Btu/hr)",
            "Required Sensible (Btu/hr)",
            "Required CFM",
            "Required ESP (in.wg)",
            "Required ESP Source",
            "Available Airflow-Point ESP (in.wg)",
            "Outdoor (°C)",
            "Fan",
            "Sound dB(A)",
            "Power Supply",
            "EER",
            "Power (kW)",
            f"Annual ({currency})",
            "Status",
        ] + report_builder.SPEC_HEADERS
        self._updating_cart = True
        try:
            self.cart_table.setColumnCount(len(headers))
            self.cart_table.setHorizontalHeaderLabels(headers)
            self.cart_table.setRowCount(len(self.cart))
            total_annual = 0.0
            for r, item in enumerate(self.cart.values()):
                power_kw, annual = self._compute_energy_for(item, hours, tariff)
                total_annual += annual
                eer_val = item.get("eer", 0)
                cells = [
                    item["system"],
                    item["catalog"],
                    item["model"],
                    f"{item['class_kbtu']:g}",
                    item.get("indoor_model", "") or "—",
                    item.get("outdoor_model", "") or "—",
                    item.get("indoor_dims", "") or "—",
                    item.get("outdoor_dims", "") or "—",
                    f"{item['total_btu']:,.0f}",
                    f"{item['sensible_btu']:,.0f}",
                    f"{item['cfm']:,.0f}",
                    (f"{float(item['required_esp_inwg']):.3f}"
                     if item.get("required_esp_inwg") is not None
                     else "Unknown / unverified"),
                    str(
                        (item.get("required_esp_provenance") or {}).get(
                            "source_reference"
                        )
                        or "Source not captured"
                    ),
                    (f"{float(item['airflow_esp_inwg']):.3f}"
                     if item.get("airflow_esp_inwg") is not None
                     else "Unknown / unverified"),
                    str(item["outdoor"]),
                    item["fan"],
                    f"{item.get('sound_dba', 0):.1f}" if item.get("sound_dba") else "—",
                    item.get("power_supply", "") or "—",
                    f"{eer_val:.2f}" if eer_val else "—",
                    f"{power_kw:.2f}" if power_kw > 0 else "—",
                    f"{annual:,.0f}" if annual > 0 else "—",
                    item["status"],
                ] + self._cart_site_cells(item)
                for c, text in enumerate(cells):
                    cell = QTableWidgetItem(str(text))
                    cell.setTextAlignment(Qt.AlignCenter)
                    self.cart_table.setItem(r, c, cell)
            self.cart_table.resizeRowsToContents()
        finally:
            self._updating_cart = False

        n = len(self.cart)
        has = n > 0
        self.cart_remove_btn.setEnabled(False)
        self.cart_clear_btn.setEnabled(has)
        self.cart_export_btn.setEnabled(has)
        if hasattr(self, "cart_dxf_btn"):
            self.cart_dxf_btn.setEnabled(has)
        if n:
            self.cart_grp.setTitle(
                f"🛒 Selection Cart — {n} system(s) | "
                f"{total_annual:,.0f} {currency}/year"
            )
            self.lbl_cart_hint.setText(
                f"🛒  {n} item(s) in cart — click “Export Cart” to save "
                f"them all in one file."
            )
        else:
            self.cart_grp.setTitle("🛒 Selection Cart")
            self.lbl_cart_hint.setText(
                "Add one model per system from the Results table, "
                "then export them all in ONE file."
            )
        self._refresh_shell()

    # ── [NEW] Energy helpers ──────────────────────────────────
    def _energy_params(self):
        """Return (hours, tariff, currency) safely — with defaults."""
        try:
            hours = int(self.hours_per_year.value())
        except (TypeError, ValueError):
            hours = 2000
        self._tariff_defaulted = False
        try:
            tariff = float((self.tariff.text() or "").replace(",", ".").strip())
            if tariff <= 0:
                raise ValueError
        except (TypeError, ValueError):
            tariff = 2.0  # explicit default, flagged in UI
            self._tariff_defaulted = True
        currency = "EGP"
        if self.currency_sym.text().strip():
            currency = self.currency_sym.text().strip()
        return hours, tariff, currency

    def _compute_energy_for(self, item, hours, tariff):
        """Return (power_kw, annual_cost) for one cart entry."""
        eer = float(item.get("eer", 0) or 0)
        cap = float(item.get("rated_capacity", 0) or 0)
        if eer <= 0 or cap <= 0:
            return 0.0, 0.0
        power_kw = cap / eer / 1000.0
        annual = power_kw * float(hours) * float(tariff)
        return power_kw, annual

    def _recompute_cart_costs(self, *_):
        """Slot: re-render the cart when hours / tariff / currency change."""
        if hasattr(self, "cart_table"):
            self._render_cart()

        n = len(self.cart)
        has = n > 0
        self.cart_remove_btn.setEnabled(False)
        self.cart_clear_btn.setEnabled(has)
        self.cart_export_btn.setEnabled(has)
        if hasattr(self, "cart_dxf_btn"):
            self.cart_dxf_btn.setEnabled(has)
        if n:
            self.lbl_cart_hint.setText(
                f"🛒  {n} item(s) in cart — click “Export Cart” to save "
                f"them all in one file."
            )
        else:
            self.lbl_cart_hint.setText(
                "Add one model per system from the Results table, "
                "then export them all in ONE file."
            )

    def _on_cart_selection(self):
        if getattr(self, "_updating_cart", False):
            return
        rows = {it.row() for it in self.cart_table.selectedItems()}
        self.cart_remove_btn.setEnabled(bool(rows))

    def _remove_from_cart(self):
        rows = {it.row() for it in self.cart_table.selectedItems()}
        if not rows:
            return
        from integration.equipment_cart_integration import remove_equipment_selection

        keys = list(self.cart.keys())
        removed = 0
        ctx = self._equipment_context()
        for r in sorted(rows, reverse=True):
            if 0 <= r < len(keys):
                sys_key = keys[r]
                item = self.cart.get(sys_key) or {}
                if item.get("selection_confirmed") or any(k[0] == sys_key for k in self._confirmed_selections):
                    remove_equipment_selection(ctx, sys_key, reason="Removed equipment from cart.")
                    self.project_relationships = ctx.project_relationships
                else:
                    self.cart.pop(sys_key, None)
                removed += 1
        if removed:
            self._mark_project_dirty()
            self._p3_render_saved()
            self._refresh_relationship_diagnostics()
        self._render_cart()
        self.status.setText(f"🗑  Removed {removed} item(s) from cart.")
        self.status.setStyleSheet("color: #9ca3af;")

    def _clear_cart(self):
        if not self.cart:
            return
        reply = QMessageBox.question(
            self,
            "Clear Selection Cart?",
            f"This will remove all {len(self.cart)} selected systems.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        from integration.equipment_cart_integration import remove_equipment_selection

        ctx = self._equipment_context()
        for sys_key in list(self.cart.keys()):
            item = self.cart.get(sys_key) or {}
            if item.get("selection_confirmed") or any(k[0] == sys_key for k in self._confirmed_selections):
                remove_equipment_selection(ctx, sys_key, reason="Cart cleared.")
                self.project_relationships = ctx.project_relationships
            else:
                self.cart.pop(sys_key, None)
        self._mark_project_dirty()
        self._p3_render_saved()
        self._refresh_relationship_diagnostics()
        self._render_cart()
        self.status.setText("Cart cleared.")
        self.status.setStyleSheet("color: #9ca3af;")

    def _prepare_cart_rows(self):
        hours, tariff, currency = self._energy_params()
        from airflow_utils import airflow_summary_text, design_airflow_cfm
        headers = [
            "System",
            "Catalog",
            "System Model",
            "Rated (kBTU)",
            "Indoor Unit",
            "Outdoor Unit",
            "Indoor Dims",
            "Outdoor Dims",
            "Rated Capacity (Btu/hr)",
            "EER",
            "Power (kW)",
            f"Annual Cost ({currency}/year)",
            "Sound (dB(A))",
            "Power Supply",
            "Required Total Load (Btu/hr)",
            "Required Sensible Load (Btu/hr)",
            "Required CFM",
            "Available Unit CFM",
            "Diffuser Design CFM",
            "Selected Airflow-Point ESP (in.wg)",
            "Airflow Reconciliation / Provenance",
            "Required ESP (in.wg)",
            "Required ESP Source / Status",
            "Available Airflow-Point ESP (in.wg)",
            "Outdoor (°C)",
            "Fan Speed",
            "Selection Status",
            "Diffuser Status",
            "Legacy T50-proxy/L screening",
            "Diffuser ΔT (°F)",
            "Diffuser Warnings / Errors",
        ] + report_builder.SPEC_HEADERS
        rows = []
        from diffuser_report import _solve_system_diffuser
        for item in self.cart.values():
            power_kw, annual = self._compute_energy_for(item, hours, tariff)
            diffuser = _solve_system_diffuser(item)
            diffuser_status = (
                "Feasible" if "error" not in diffuser else "Not feasible")
            screening = (
                "Within band" if diffuser.get("adpi_ok")
                else "Review estimate"
            ) if "error" not in diffuser else "Unverified"
            diffuser_warnings = diffuser.get("warnings", [])
            if diffuser.get("error"):
                diffuser_warnings = [diffuser["error"]]
            rows.append(
                [
                    item["system"],
                    item["catalog"],
                    item["model"],
                    int(item["class_kbtu"]) if item["class_kbtu"] else 0,
                    item.get("indoor_model", "") or "—",
                    item.get("outdoor_model", "") or "—",
                    item.get("indoor_dims", "") or "—",
                    item.get("outdoor_dims", "") or "—",
                    int(item.get("rated_capacity", 0) or 0),
                    round(item.get("eer", 0) or 0, 2),
                    round(power_kw, 2),
                    round(annual, 0),
                    round(item.get("sound_dba", 0) or 0, 1),
                    item.get("power_supply", "") or "—",
                    int(item["total_btu"]),
                    int(item["sensible_btu"]),
                    float(item.get("required_cfm", item["cfm"])),
                    (item["available_unit_cfm"]
                     if item.get("available_unit_cfm") is not None
                     else "Unknown / unverified"),
                    design_airflow_cfm(item) or "Unknown / unverified",
                    (item["airflow_esp_inwg"]
                     if item.get("airflow_esp_inwg") is not None
                     else "Unknown"),
                    airflow_summary_text(item),
                    (round(float(item["required_esp_inwg"]), 3)
                     if item.get("required_esp_inwg") is not None
                     else "Unknown / unverified"),
                    (
                        str(
                            (item.get("required_esp_provenance") or {}).get(
                                "source_reference"
                            )
                            or "Source not captured"
                        )
                        + " ["
                        + str(
                            (item.get("required_esp_provenance") or {}).get(
                                "status", "SOURCE_NOT_CAPTURED"
                            )
                        )
                        + "]"
                    ),
                    (round(float(item["airflow_esp_inwg"]), 3)
                     if item.get("airflow_esp_inwg") is not None
                     else "Unknown / unverified"),
                    item["outdoor"],
                    item["fan"],
                    item["status"],
                    diffuser_status,
                    screening,
                    (f"{diffuser['delta_t_f']:.1f}"
                     if diffuser.get("delta_t_f") is not None else "Unverified"),
                    "; ".join(diffuser_warnings),
                ]
                + self._cart_site_cells(item)
            )
        return headers, rows

    def _export_cart(self, fmt=None):
        """Save every cart item into ONE file (Excel/CSV/Word/PDF/HTML/JSON/MD)."""
        if not self.cart:
            QMessageBox.warning(self, "Empty Cart", "Add at least one model first.")
            return

        if not isinstance(fmt, str):
            fmt = self.export_format.currentText()
        ext, filt = FORMATS.get(fmt, ("xlsx", "Excel Files (*.xlsx)"))

        path, _ = QFileDialog.getSaveFileName(
            self, "Export Cart", f"cart_selection.{ext}", filt
        )
        if not path:
            return

        try:
            if ext == "docx":
                self._build_cart_word_report(path)
            elif ext == "dxf":
                headers, rows, sec_tables = self._prepare_schedule_dxf_rows()
                from exporters import export_dxf

                export_dxf(
                    path,
                    headers,
                    rows,
                    title="DUCT DX EQUIPMENT SCHEDULE",
                    secondary_tables=sec_tables,
                )
            elif ext == "xlsx":
                # Excel: main summary sheet + second "Diffusers" sheet
                from diffuser_report import add_diffuser_sheet_to_excel
                from exporters import export_excel

                headers, rows = self._prepare_cart_rows()
                summary = (
                    f"Selection Cart — {len(self.cart)} system(s). "
                    f"One row per system; loads shown are the values "
                    f"at the moment each model was added."
                )
                cart_items = list(self.cart.values())

                def _builder(wb):
                    add_diffuser_sheet_to_excel(
                        wb, cart_items, application="office_priv"
                    )

                export_excel(path, headers, rows, summary, extra_sheet_builder=_builder)
            else:
                headers, rows = self._prepare_cart_rows()
                summary = (
                    f"Selection Cart — {len(self.cart)} system(s). "
                    f"One row per system; loads shown are the values "
                    f"at the moment each model was added."
                )
                export_table(path, ext, headers, rows, summary)
            self.status.setText(f"✅  Cart exported → {path}")
            self.status.setStyleSheet("color: #34d399;")
            QMessageBox.information(
                self, "Export Successful", f"{len(self.cart)} item(s) saved to:\n{path}"
            )
        except (OSError, ValueError, TypeError, KeyError, IndexError,
                RuntimeError, sqlite3.Error, ImportError) as exc:
            logging.getLogger(__name__).exception("Cart export failed")
            QMessageBox.critical(self, "Export Error", str(exc))

    def _build_cart_word_report(self, path):
        """Generate a Word report with one block per system in the cart."""
        from datetime import datetime as _dt

        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Cm, Pt, RGBColor

        from report_builder import load_model_data, render_system_block

        doc = Document()
        for section in doc.sections:
            section.top_margin = Cm(1.5)
            section.bottom_margin = Cm(1.5)
            section.left_margin = Cm(2.0)
            section.right_margin = Cm(2.0)

        # ── Cover page ────────────────────────────────────────
        title = doc.add_heading("HVAC Equipment Selection Report", level=0)
        title.alignment = WD_ALIGN_PARAGRAPH.CENTER

        sub = doc.add_paragraph()
        sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = sub.add_run(f"{len(self.cart)} system(s) selected")
        run.bold = True
        run.font.size = Pt(12)

        meta = doc.add_paragraph()
        meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = meta.add_run(
            f"Generated: {_dt.now().astimezone().strftime('%Y-%m-%d %H:%M')}")
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0x6B, 0x72, 0x80)
        doc.add_paragraph()

        # ── Summary table ─────────────────────────────────────
        doc.add_heading("Summary of Selected Units", level=1)

        hours, tariff, currency = self._energy_params()

        summary_cols = [
            "System",
            "Model",
            "Rated (kBTU)",
            "Required Total (Btu/hr)",
            "Required CFM",
            "EER",
            "Power (kW)",
            f"Annual ({currency}/yr)",
            "Selection Status",
        ]
        stbl = doc.add_table(rows=1, cols=len(summary_cols))
        stbl.style = "Light Grid Accent 1"
        hdr = stbl.rows[0].cells
        for i, name in enumerate(summary_cols):
            hdr[i].text = name
            for p in hdr[i].paragraphs:
                for r in p.runs:
                    r.bold = True
                    r.font.size = Pt(9)

        total_annual = 0.0
        for item in self.cart.values():
            power_kw, annual = self._compute_energy_for(item, hours, tariff)
            total_annual += annual
            cells = stbl.add_row().cells
            cells[0].text = item["system"]
            cells[1].text = item["model"]
            cells[2].text = f"{item['class_kbtu']:g}"
            cells[3].text = f"{item['total_btu']:,.0f}"
            cells[4].text = (
                f"{item.get('required_cfm', item['cfm']):,.0f}")
            cells[5].text = f"{item.get('eer', 0):.2f}" if item.get("eer") else "—"
            cells[6].text = f"{power_kw:.2f}" if power_kw > 0 else "—"
            cells[7].text = f"{annual:,.0f}" if annual > 0 else "—"
            cells[8].text = item["status"]
            for c in cells:
                for p in c.paragraphs:
                    for r in p.runs:
                        r.font.size = Pt(9)

        if total_annual > 0:
            tot = doc.add_paragraph()
            tot.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            run = tot.add_run(
                f"Total estimated annual cost: "
                f"{total_annual:,.0f} {currency}/year "
                f"({hours:,} h/yr @ {tariff:.3f} {currency}/kWh)"
            )
            run.bold = True
            run.font.size = Pt(10)
            run.font.color.rgb = RGBColor(0x05, 0x96, 0x69)

        # ── Electrical & site summary (one row per system) ────
        doc.add_heading("Electrical & Site Summary", level=1)
        site_cols = ["System", "Model"] + list(report_builder.SPEC_HEADERS)
        etbl = doc.add_table(rows=1, cols=len(site_cols))
        etbl.style = "Light Grid Accent 1"
        for i, name in enumerate(site_cols):
            etbl.rows[0].cells[i].text = name
            for p in etbl.rows[0].cells[i].paragraphs:
                for r in p.runs:
                    r.bold = True
                    r.font.size = Pt(8)
        for item in self.cart.values():
            cells = etbl.add_row().cells
            vals = [item["system"], item["model"]] + self._cart_site_cells(item)
            for i, v in enumerate(vals):
                cells[i].text = str(v)
                for p in cells[i].paragraphs:
                    for r in p.runs:
                        r.font.size = Pt(8)
        note = doc.add_paragraph(
            "MCA/MOP/cable marked Estimated are indicative only (MCA = 1.25 × "
            "running current); confirm against the unit nameplate and "
            'installation manual. "—" = not published in the catalog.'
        )
        for r in note.runs:
            r.italic = True
            r.font.size = Pt(8)

        # ── Per-system blocks ─────────────────────────────────
        for item in self.cart.values():
            dc = {
                "total_btu": item["total_btu"],
                "sensible_btu": item["sensible_btu"],
                "cfm": item["cfm"],
                "required_cfm": item.get("required_cfm", item["cfm"]),
                "design_cfm": item.get("design_cfm", item["cfm"]),
                "available_unit_cfm": item.get("available_unit_cfm"),
                "airflow_provenance": item.get(
                    "airflow_provenance", "unknown_unverified"),
                "airflow_source": item.get("airflow_source", "not recorded"),
                "available_unit_cfm_status": item.get(
                    "available_unit_cfm_status", "unknown_unverified"),
                "airflow_esp_inwg": item.get("airflow_esp_inwg"),
                "esp": item["esp"],
                "required_esp_inwg": item.get(
                    "required_esp_inwg", item.get("requested_esp_inwg")
                ),
                "required_esp_provenance": item.get("required_esp_provenance"),
                "available_esp_provenance": item.get("available_esp_provenance"),
                "esp_provenance": item.get("esp_provenance", "unknown_unverified"),
                "heating_btu": item.get("heating_btu", 0),
                "outdoor_db": item["outdoor"],
                "fan_speed": item["fan"],
            }
            if item.get("units"):
                available_text = (
                    f"{item['available_unit_cfm']:,.0f} CFM "
                    f"({item.get('airflow_provenance', 'unverified')})"
                    if item.get("available_unit_cfm") is not None else
                    "Unknown / incompatible or unverified operating points")
                doc.add_page_break()
                doc.add_heading(
                    f"{item['system']} — Combined: {item['model']}", level=1
                )
                doc.add_paragraph(
                    f"Required: {item['total_btu']:,.0f} Btu/hr total · "
                    f"{item['sensible_btu']:,.0f} sensible · "
                    f"{item.get('required_cfm', item['cfm']):,.0f} CFM "
                    f"required; diffuser design uses "
                    f"{item.get('design_cfm', item['cfm']):,.0f} CFM.  "
                    f"Combined rated: {item['rated_capacity']:,.0f} Btu/hr · "
                    f"{item.get('combined_sens', 0):,.0f} sensible. "
                    f"Selected-unit catalog-point airflow: {available_text}. "
                    f"The units run in parallel; each block below shows one model "
                    f"against its proportional calculated load share, not a "
                    f"verified delivered-airflow allocation."
                )
                tot_cap = item["rated_capacity"] or 1.0
                for u in item["units"]:
                    share = u["cap"] / tot_cap  # per physical unit
                    ucd = dict(dc)
                    for k in ("total_btu", "sensible_btu", "cfm", "heating_btu"):
                        ucd[k] = dc.get(k, 0) * share
                    ucd["required_cfm"] = ucd["cfm"]
                    ucd["design_cfm"] = ucd["cfm"]
                    ucd["available_unit_cfm"] = u.get("airflow_cfm")
                    ucd["airflow_provenance"] = u.get(
                        "airflow_provenance", "unknown_unverified")
                    ucd["airflow_source"] = u.get(
                        "airflow_source", "not recorded")
                    ucd["available_unit_cfm_status"] = u.get(
                        "airflow_provenance", "unknown_unverified")
                    ucd["airflow_esp_inwg"] = u.get("airflow_esp_inwg")
                    udata = load_model_data(
                        DB, u["model"], ucd, u.get("table_prefix", "")
                    )
                    if udata is None:
                        doc.add_paragraph(
                            f"⚠ Could not load {u['model']} from the database."
                        )
                        continue
                    doc.add_page_break()
                    render_system_block(
                        doc,
                        f"{item['system']} — {u['qty']}× {u['model']}",
                        udata,
                        ucd,
                        heading_level=2,
                        hours_per_year=hours,
                        tariff=tariff,
                        currency=currency,
                    )
                continue
            data = load_model_data(DB, item["model"], dc, item.get("table_prefix", ""))
            doc.add_page_break()
            if data is None:
                doc.add_heading(f"{item['system']} — {item['model']}", level=1)
                p = doc.add_paragraph(
                    "⚠ Could not load this model from the database. "
                    "The row is preserved in the summary above."
                )
                for r in p.runs:
                    r.italic = True
                    r.font.color.rgb = RGBColor(0xB4, 0x53, 0x09)
                continue
            render_system_block(
                doc,
                item["system"],
                data,
                dc,
                heading_level=1,
                hours_per_year=hours,
                tariff=tariff,
                currency=currency,
            )

        # ── Diffuser Selection & Layout (all systems) ────────
        try:
            from diffuser_report import add_diffuser_summary

            add_diffuser_summary(
                doc, list(self.cart.values()), application="office_priv"
            )
        except (OSError, ValueError, TypeError, KeyError, IndexError,
                RuntimeError, sqlite3.Error, ImportError) as exc:
            logging.getLogger(__name__).exception("Diffuser report generation failed")
            doc.add_page_break()
            doc.add_heading("Diffuser Selection & Layout", level=1)
            _wp = doc.add_paragraph(
                "The diffuser section could not be generated automatically."
                f"\nReason: {exc}\n"
                "Run diffuser_cli.py --batch to produce it separately."
            )
            for r in _wp.runs:
                r.italic = True
                r.font.size = Pt(9)
                r.font.color.rgb = RGBColor(0xB4, 0x53, 0x09)

        # ── Footer (LAST so it stays on the final page) ──────
        doc.add_paragraph()
        footer = doc.add_paragraph()
        footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = footer.add_run(
            "Generated by Duct DX Equipment Selector — "
            "Carrier / Miraco Satellite Series"
        )
        run.font.size = Pt(8)
        run.italic = True
        run.font.color.rgb = RGBColor(0x9C, 0xA3, 0xAF)

        doc.save(str(path))

    # ═══════════════════════════════════════════════════════════
    #  [NEW]  Batch HAP systems — upload / navigate / auto-search
    # ═══════════════════════════════════════════════════════════

    def open_batch_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select HAP Systems Design Report",
            "",
            "Reports (*.rtf *.RTF *.pdf *.PDF *.png *.PNG *.jpg *.JPG *.jpeg *.JPEG "
            "*.bmp *.tif *.tiff)",
        )
        if path:
            self._start_extraction(path, batch=True)

    def _on_batch_error(self, msg):
        self.upload.setEnabled(True)
        self.batch_upload_btn.setEnabled(True)
        if hasattr(self, "manual_btn"):
            self.manual_btn.setEnabled(True)
        self.status.setText("❌ Batch OCR error: " + msg)
        self.status.setStyleSheet("color: #fca5a5;")
        QMessageBox.warning(
            self,
            "Unable to process file",
            ui_shell.friendly_error(msg, getattr(self, "_loaded_path", "")),
        )

    def _on_batch_extract_done(self, text):
        self.raw = text
        self.debug.setPlainText(text)
        self.upload.setEnabled(True)
        self.batch_upload_btn.setEnabled(True)
        if hasattr(self, "manual_btn"):
            self.manual_btn.setEnabled(True)

        self.systems = parse_all_systems(text)
        # Parse the same extracted text through the structured, provenance-aware
        # Phase 2 path. The legacy dictionaries below remain untouched so Phase 1
        # equipment selection and saved projects retain their existing contract.
        self._record_hap_import(text)

        if not self.systems:
            # No system headers — fall back to single-system mode
            parsed = parse_hap_detailed(text)
            self._apply_result(
                {
                    "total_btu": parsed["total_btu"],
                    "sensible_btu": parsed["sensible_btu"],
                    "cfm": parsed["cfm"],
                    "heating_btu": parsed["heating_btu"],
                    "esp": parsed["esp"],
                    "floor_area": 0,
                    "project_name": "",
                    "warnings": parsed["warnings"],
                    "critical_errors": parsed["critical_errors"],
                    "validation_status": parsed["validation_status"],
                    "validation_override_reason": parsed[
                        "validation_override_reason"],
                }
            )
            QMessageBox.information(
                self,
                "Single System Only",
                'No "Air System Information" headers were found '
                "in this report.\n\n"
                "The file was loaded as a single system instead.",
            )
            self._p3_refresh_systems()
            return

        self._current_system_idx = -1
        self._render_systems_table()
        self._p3_refresh_systems()
        self.systems_grp.setVisible(True)
        self.systems_grp.setTitle(
            f"📚 HAP Systems (Batch) — {len(self.systems)} loaded"
        )

        # Auto-select the first row
        self._select_system_row(0)

        self.status.setText(
            f"📚 {len(self.systems)} system(s) loaded. "
            f"Click a row or use Prev/Next to browse."
        )
        self.status.setStyleSheet("color: #22d3ee;")
        ui_shell.go_page(self, ui_shell.P_SYS)

    def _render_systems_table(self):
        """Rebuild the Systems table from self.systems."""
        if not hasattr(self, "systems_table"):
            return

        headers = [
            "System",
            "Load (Btu/hr)",
            "Sensible (Btu/hr)",
            "CFM",
            "ESP (in.wg)",
            "Status",
            "Model",
        ]
        self._updating_systems = True
        try:
            self.systems_table.setColumnCount(len(headers))
            self.systems_table.setHorizontalHeaderLabels(headers)
            self.systems_table.setRowCount(len(self.systems))
            for r, s in enumerate(self.systems):
                esp_txt = f"{s['esp']:.3f}" if s.get("esp") else "—"
                cells = [
                    s["name"],
                    f"{s['total_btu']:,.0f}" if s["total_btu"] else "—",
                    f"{s['sensible_btu']:,.0f}" if s["sensible_btu"] else "—",
                    f"{s['cfm']:,.0f}" if s["cfm"] else "—",
                    esp_txt,
                    s["status"],
                    s["model"] or "—",
                ]
                for c, text in enumerate(cells):
                    cell = QTableWidgetItem(str(text))
                    cell.setTextAlignment(Qt.AlignCenter)
                    if s["status"] == "Added":
                        cell.setForeground(QBrush(QColor("#34d399")))
                    elif s["status"] == "Searched":
                        cell.setForeground(QBrush(QColor("#fbbf24")))
                    self.systems_table.setItem(r, c, cell)
            self.systems_table.resizeRowsToContents()
        finally:
            self._updating_systems = False

        self._update_systems_nav()

    def _update_systems_nav(self):
        if not hasattr(self, "lbl_nav_pos"):
            return
        self._refresh_shell()
        n = len(self.systems)
        if n == 0:
            self.lbl_nav_pos.setText("—")
            return
        i = self._current_system_idx
        if 0 <= i < n:
            done = sum(1 for s in self.systems if s["status"] == "Added")
            self.lbl_nav_pos.setText(f"{i + 1}/{n}  •  {done} done")
        else:
            self.lbl_nav_pos.setText(f"—/{n}")

    def _select_system_row(self, idx):
        """Select row idx in the systems table + load its data."""
        if not (0 <= idx < len(self.systems)):
            return
        self._updating_systems = True
        try:
            self.systems_table.clearSelection()
            self.systems_table.selectRow(idx)
        finally:
            self._updating_systems = False
        self._load_system_into_fields(idx)

    def _load_system_into_fields(self, idx, *, run_legacy_search=True):
        """Load one system; optionally run the separate legacy catalog search."""
        if not (0 <= idx < len(self.systems)):
            return
        s = self.systems[idx]
        previous_system_idx = self._current_system_idx
        self._current_system_idx = idx
        combo_changed = self._p3_sync_system_combo(
            system_id=str(s.get("name") or "").strip()
        )
        if combo_changed and previous_system_idx != idx:
            self._p3_reset_active_selection(
                f"Active system changed to {s.get('name')}. Load Requirements "
                "before requesting or confirming equipment.")
        self._hap_validation_status = str(s.get("validation_status") or "VALID")
        self._hap_validation_issues = tuple(
            str(issue) for issue in (
                list(s.get("warnings") or []) +
                list(s.get("critical_errors") or [])
            )
        )
        self._hap_validation_warnings = tuple(
            str(issue) for issue in (s.get("warnings") or []))
        self._hap_validation_critical_errors = tuple(
            str(issue) for issue in (s.get("critical_errors") or []))
        self._hap_validation_override_reason = s.get(
            "validation_override_reason")

        # Replace every HAP field when switching systems. In particular,
        # zero and missing values must clear the previous system's values
        # rather than leaving stale inputs in the active search form.
        for key, widget in (
                ("total_btu", self.btu),
                ("sensible_btu", self.sens),
                ("cfm", self.cfm),
                ("heating_btu", self.heat)):
            value = s.get(key)
            widget.clear()
            if value is not None:
                widget.setText(f"{value:.0f}")

        has_esp = self._apply_imported_esp(s.get("esp"))

        if run_legacy_search:
            # The legacy Catalog Search owns its own status transition and search.
            if s["status"] == "Pending":
                s["status"] = "Searched"
                self._render_systems_table()
            self.search()
        self._update_systems_nav()

        if not run_legacy_search:
            self.status.setText(
                f"{s['name']}: active for Engineering Selection (Phase 3). "
                "Load Requirements before evaluating equipment."
            )
            self.status.setStyleSheet("color: #93c5fd;")
        elif has_esp:
            self.status.setText(
                f"📚 {s['name']}: {s['total_btu']:,.0f} Btu/hr  •  "
                f"{s['cfm']:,.0f} CFM  —  click ⭐ Add Best Match"
            )
            self.status.setStyleSheet("color: #22d3ee;")
        else:
            self.status.setText(
                f"📚 {s['name']}: ESP unavailable; enter a documented system "
                "ESP before equipment selection."
            )
            self.status.setStyleSheet("color: #fbbf24;")

    def _on_system_selected(self):
        if getattr(self, "_updating_systems", False):
            return
        rows = self.systems_table.selectionModel().selectedRows()
        if not rows:
            return
        self._load_system_into_fields(rows[0].row())

    def _navigate_system(self, delta):
        n = len(self.systems)
        if n == 0:
            return
        i = self._current_system_idx
        if i < 0:
            i = 0 if delta > 0 else n - 1
        else:
            i = (i + delta) % n
        self._select_system_row(i)

    def _go_to_next_pending(self):
        """Advance to the next Pending system, else stay."""
        n = len(self.systems)
        if n == 0:
            return
        start = max(self._current_system_idx, 0)
        for step in range(1, n + 1):
            idx = (start + step) % n
            if self.systems[idx]["status"] != "Added":
                self._select_system_row(idx)
                return
        # All done
        self.status.setText("✅ All systems have been added to the cart!")
        self.status.setStyleSheet("color: #34d399;")

    # ═══════════════════════════════════════════════════════════
    #  [NEW]  Diffuser Selection  —  per-system Al-Andalosia pick
    # ═══════════════════════════════════════════════════════════

    def _clear_diffuser_candidate_choices(self):
        """Remove candidate state that cannot be proven to belong to the active system."""
        combo = getattr(self, "diff_candidate_combo", None)
        self._diffuser_candidate_options = []
        self._diffuser_quantity_option_keys = set()
        self._diffuser_candidate_system_key = None
        if combo is not None:
            was_blocked = combo.blockSignals(True)
            try:
                combo.clear()
                combo.setEnabled(False)
            finally:
                combo.blockSignals(was_blocked)
        if hasattr(self, "diff_quantity_label"):
            self.diff_quantity_label.setText("Quantity: —")
        for name in ("diff_qty_minus_btn", "diff_qty_plus_btn"):
            button = getattr(self, name, None)
            if button is not None:
                button.setEnabled(False)

    def _populate_diffuser_candidate_choices(self, options, selected_index=0):
        """Display candidates only for the system whose calculation produced them."""
        combo = getattr(self, "diff_candidate_combo", None)
        if combo is None:
            return
        from diffuser_calculator import option_key, adjust_option_key
        sys_name = self.diff_sys_combo.currentText()
        self._diffuser_candidate_options = list(options or [])
        self._diffuser_candidate_system_key = sys_name or None
        was_blocked = combo.blockSignals(True)
        try:
            combo.clear()
            if not self._diffuser_candidate_options:
                self._diffuser_quantity_option_keys = set()
                combo.setEnabled(False)
                if hasattr(self, "diff_quantity_label"):
                    self.diff_quantity_label.setText("Quantity: —")
                for name in ("diff_qty_minus_btn", "diff_qty_plus_btn"):
                    button = getattr(self, name, None)
                    if button is not None:
                        button.setEnabled(False)
                return
            for idx, option in enumerate(self._diffuser_candidate_options):
                combo.addItem(
                    f"{idx + 1}. {option.model} {option.size_label} - "
                    f"{option.qty} × {option.cfm_per_unit:,.0f} CFM",
                    option_key(option),
                )
            requested_index = (
                None if selected_index is None else int(selected_index)
            )
            if (requested_index is None or requested_index < 0
                    or requested_index >= combo.count()):
                combo.setCurrentIndex(-1)
                combo.setEnabled(True)
                if hasattr(self, "diff_quantity_label"):
                    self.diff_quantity_label.setText("Quantity: —")
                for name in ("diff_qty_minus_btn", "diff_qty_plus_btn"):
                    button = getattr(self, name, None)
                    if button is not None:
                        button.setEnabled(False)
                return
            combo.setEnabled(combo.count() > 1)
            combo.setCurrentIndex(requested_index)
            selected = self._diffuser_candidate_options[requested_index]
            if hasattr(self, "diff_quantity_label"):
                self.diff_quantity_label.setText(f"Quantity: {selected.qty}")
            quantity_keys = getattr(self, "_diffuser_quantity_option_keys", set())
            for name, delta in (("diff_qty_minus_btn", -1), ("diff_qty_plus_btn", 1)):
                button = getattr(self, name, None)
                if button is not None:
                    button.setEnabled(
                        adjust_option_key(option_key(selected), delta) in quantity_keys)
        finally:
            combo.blockSignals(was_blocked)

    def _adjust_diffuser_quantity(self, delta):
        """Change only the selected model/size quantity and re-run engineering checks."""
        sys_name = self.diff_sys_combo.currentText()
        combo = getattr(self, "diff_candidate_combo", None)
        if (not sys_name or sys_name not in self.cart or combo is None
                or getattr(self, "_diffuser_calculation_pending", False)
                or getattr(self, "_diffuser_candidate_system_key", None) != sys_name):
            return
        from diffuser_calculator import adjust_option_key, option_key
        options = getattr(self, "_diffuser_candidate_options", [])
        index = combo.currentIndex()
        if (index < 0 or index >= len(options)
                or combo.currentData() != option_key(options[index])):
            return
        current_key = combo.currentData()
        next_key = adjust_option_key(current_key, delta)
        if next_key is None:
            self.status.setText(
                "Quantity must remain between 1 and 24 diffusers.")
            return
        if next_key not in getattr(self, "_diffuser_quantity_option_keys", set()):
            self.status.setText(
                "This diffuser model/size has no catalog-supported candidate "
                "at the requested quantity.")
            return
        _, _, quantity_text = next_key.rsplit("|", 2)
        saved = self.cart[sys_name].setdefault("diffuser_selection", {})
        saved["selected_option_index"] = combo.currentIndex()
        saved["selected_option_key"] = next_key
        if hasattr(self, "diff_quantity_label"):
            self.diff_quantity_label.setText(f"Quantity: {quantity_text} (recalculating)")
        for name in ("diff_qty_minus_btn", "diff_qty_plus_btn"):
            button = getattr(self, name, None)
            if button is not None:
                button.setEnabled(False)
        self._mark_project_dirty()
        self._calculate_current_diffuser()

    def _compare_diffuser_candidates(self):
        """Open a side-by-side engineering screening comparison for this system."""
        active_system = self.diff_sys_combo.currentText()
        candidates = (
            list(getattr(self, "_diffuser_candidate_options", []) or [])
            if getattr(self, "_diffuser_candidate_system_key", None) == active_system
            else [])
        if not candidates:
            QMessageBox.information(
                self, "No Candidates", "Recalculate this system before comparing candidates.")
            return
        current_key = (
            self.diff_candidate_combo.currentData()
            if hasattr(self, "diff_candidate_combo") else None)
        dialog = DiffuserCandidateComparisonDialog(
            candidates, selected_key=current_key, parent=self)
        if dialog.exec() != QDialog.Accepted or not dialog.selected_option_key:
            return
        combo = getattr(self, "diff_candidate_combo", None)
        index = combo.findData(dialog.selected_option_key) if combo is not None else -1
        if index >= 0:
            combo.setCurrentIndex(index)
        else:
            sys_name = self.diff_sys_combo.currentText()
            if sys_name in self.cart:
                saved = self.cart[sys_name].setdefault("diffuser_selection", {})
                saved["selected_option_key"] = dialog.selected_option_key
                self._mark_project_dirty()
                self._calculate_current_diffuser()

    def _on_diffuser_candidate_changed(self):
        """Persist only a candidate produced for the currently active system."""
        sys_name = self.diff_sys_combo.currentText()
        if (not sys_name or sys_name not in self.cart
                or getattr(self, "_diffuser_calculation_pending", False)):
            return
        combo = getattr(self, "diff_candidate_combo", None)
        if (combo is None
                or getattr(self, "_diffuser_candidate_system_key", None) != sys_name
                or combo.currentIndex() < 0):
            return
        from diffuser_calculator import option_key
        options = getattr(self, "_diffuser_candidate_options", [])
        index = combo.currentIndex()
        if index >= len(options) or combo.currentData() != option_key(options[index]):
            return
        item = self.cart[sys_name]
        saved = item.setdefault("diffuser_selection", {})
        saved["selected_option_index"] = index
        # The key identifies the candidate itself, so it stays correct even if
        # the ranked list is reordered by later input changes.
        saved["selected_option_key"] = combo.currentData()
        for name in ("diff_qty_minus_btn", "diff_qty_plus_btn"):
            button = getattr(self, name, None)
            if button is not None:
                button.setEnabled(False)
        self._mark_project_dirty()
        self._calculate_current_diffuser()

    def _diffuser_canvas_face_half_extent_m(self):
        """Return the selected catalog face extent for CAD symbol drawing."""
        system_name = self.diff_sys_combo.currentText()
        item = self.cart.get(system_name, {})
        selection = item.get("diffuser_selection") or {}
        type_label = selection.get("type_label")
        model = selection.get("model")
        size_label = selection.get("size")
        selected_key = selection.get("selected_option_key")
        if selected_key and (not model or not size_label):
            parts = str(selected_key).rsplit("|", 2)
            if len(parts) == 3:
                model = model or parts[0]
                size_label = size_label or parts[1]
        if not type_label or not model or not size_label:
            return None
        try:
            from diffuser_calculator import diffuser_face_half_extent_m, get_catalog
            spec = next((candidate for candidate in get_catalog(type_label)
                         if candidate.model == model
                         and candidate.size_label == size_label), None)
            return diffuser_face_half_extent_m(spec) if spec is not None else None
        except (KeyError, TypeError, ValueError):
            return None

    def _set_diffuser_canvas_data(self, width_ft, length_ft, positions,
                                  throw_t50, model_label="CCD", *,
                                  cad_room=None, geometry=None):
        """Set the canvas while keeping CAD-only symbol inputs optional."""
        optional = {}
        if cad_room is not None:
            optional = {
                "face_half_extent_m": self._diffuser_canvas_face_half_extent_m(),
                "returns": cad_room.get("returns", []),
            }
        self.diff_canvas.set_data(
            width_ft, length_ft, positions, throw_t50, model_label,
            cad_room=cad_room, geometry=geometry, **optional)

    def _on_diffuser_sys_changed(self, *, recalculate=True):
        """Loads room and airflow parameters when selecting a system
        in the Diffusers page. Blocks every input widget while the
        values are being populated so the per-widget ``valueChanged``
        slots do not trigger eight back-to-back recalculations."""
        self._invalidate_diffuser_fallback()
        sys_name = self.diff_sys_combo.currentText()
        previous_system = getattr(self, "_diffuser_active_system_key", None)
        if previous_system != sys_name:
            # Invalidate the old worker generation before exposing another system.
            self._cancel_diffuser_worker()
            self._pending_diffuser_request = None
            self._clear_diffuser_candidate_choices()
            if hasattr(self, "diff_model_name"):
                self.diff_model_name.setText("Loading diffuser state…")
            if hasattr(self, "diff_metrics_lbl"):
                self.diff_metrics_lbl.setText(
                    "Waiting for candidates and metrics for the active system.")
            if hasattr(self, "diff_rationale_lbl"):
                self.diff_rationale_lbl.setText("")
        self._diffuser_active_system_key = sys_name or None
        if not sys_name or sys_name not in self.cart:
            self._clear_diffuser_candidate_choices()
            return
        item = self.cart[sys_name]
        from airflow_utils import airflow_summary_text, design_airflow_cfm
        if hasattr(self, "diff_airflow_lbl"):
            self.diff_airflow_lbl.setText(airflow_summary_text(item))

        ds = item.get("diffuser_selection") or {}
        if not recalculate:
            cad_room = item.get("cad_room_data")
            geometry = None
            positions = list(ds.get("positions", []) or [])
            width_ft = float(ds.get("room_w_ft", self.diff_width.value()))
            length_ft = float(ds.get("room_l_ft", self.diff_length.value()))
            if cad_room is not None:
                from diffuser_calculator import m_to_ft
                from room_geometry import RoomGeometry
                try:
                    geometry = RoomGeometry.from_dict(cad_room)
                except (KeyError, TypeError, ValueError, IndexError):
                    geometry = None
                if geometry is not None and geometry.is_valid:
                    min_x, max_x, min_y, max_y = geometry.bounding_box
                    width_ft = m_to_ft(max_x - min_x)
                    length_ft = m_to_ft(max_y - min_y)
                    positions = []
                    for diffuser in cad_room.get("diffusers", []):
                        try:
                            point = (
                                m_to_ft(float(diffuser["x_m"])),
                                m_to_ft(float(diffuser["y_m"])),
                            )
                        except (KeyError, TypeError, ValueError):
                            continue
                        if all(math.isfinite(value) for value in point):
                            positions.append(point)
            self._set_diffuser_canvas_data(
                width_ft, length_ft, positions,
                ds.get("t50_ft", 0.0),
                ds.get("model", ds.get("type_label", "CCD")),
                cad_room=cad_room, geometry=geometry)
            for widget in (self.diff_width, self.diff_length, self.diff_height):
                widget.setEnabled(cad_room is None)
                if cad_room is not None:
                    widget.setToolTip(
                        "Controlled by the current Room Designer geometry.")
            return

        area = float(item.get("floor_area_ft2", 0) or 0)
        cad_room = item.get("cad_room_data")
        if cad_room is not None:
            from diffuser_calculator import m_to_ft
            from room_geometry import RoomGeometry
            try:
                geometry = RoomGeometry.from_dict(cad_room)
            except (KeyError, TypeError, ValueError, IndexError):
                geometry = None
            if geometry is not None and geometry.is_valid:
                min_x, max_x, min_y, max_y = geometry.bounding_box
                default_w = m_to_ft(max_x - min_x)
                default_l = m_to_ft(max_y - min_y)
                default_h = m_to_ft(geometry.height_m)
            else:
                default_w = float(ds.get("room_w_ft", 20.0))
                default_l = float(ds.get("room_l_ft", 20.0))
                default_h = float(ds.get("room_h_ft", 10.0))
        else:
            side = round(math.sqrt(area), 1) if area > 0 else 20.0
            default_w = default_l = side
            default_h = 10.0

        # Block every widget that has a valueChanged / currentIndexChanged
        # handler connected to _calculate_current_diffuser.
        widgets = [
            self.diff_width,
            self.diff_length,
            self.diff_height,
            self.diff_max_nc,
            self.diff_max_dp,
            self.diff_return_cfm,
            self.diff_vcd_width_mm,
            self.diff_vcd_height_mm,
            self.diff_rvcd_diameter_in,
            self.diff_app_combo,
            self.diff_type_combo,
            self.diff_rvcd_pressure_class,
        ]
        previous_signal_states = [(widget, widget.blockSignals(True))
                                  for widget in widgets]
        try:
            self.diff_width.setValue(float(
                default_w if cad_room is not None else ds.get("room_w_ft", default_w)))
            self.diff_length.setValue(float(
                default_l if cad_room is not None else ds.get("room_l_ft", default_l)))
            self.diff_height.setValue(float(
                default_h if cad_room is not None else ds.get("room_h_ft", default_h)))
            self.diff_return_cfm.setValue(float(
                item.get("return_cfm", design_airflow_cfm(item)) or 0))
            self.diff_vcd_width_mm.setValue(float(
                item.get("vcd_duct_width_mm", 0) or 0))
            self.diff_vcd_height_mm.setValue(float(
                item.get("vcd_duct_height_mm", 0) or 0))
            self.diff_rvcd_diameter_in.setValue(float(
                item.get("rvcd_diameter_in", 0) or 0))
            self.diff_rvcd_pressure_class.setCurrentText(
                str(item.get("rvcd_pressure_class", "LP")))

            app_label = {
                "office_priv": "Office (Private)",
                "office_open": "Office (Open Plan)",
                "conference": "Conference / Meeting",
                "classroom": "Classroom",
                "hospital": "Hospital / Clinic",
                "residential": "Residential",
                "retail": "Retail / Showroom",
                "industrial": "Industrial",
                "server_room": "Server Room",
            }.get(ds.get("app_key"), "Office (Private)")
            self.diff_app_combo.setCurrentText(app_label)
            self.diff_type_combo.setCurrentText(
                str(ds.get("type_label") or "Circular (CCD)"))
            self.diff_max_nc.setValue(float(ds.get("max_nc") or 0.0))
            self.diff_max_dp.setValue(float(
                ds.get("max_dp") if ds.get("max_dp") is not None else 0.20))
        finally:
            for widget, was_blocked in previous_signal_states:
                widget.blockSignals(was_blocked)

        # Immediately display the custom CAD room when one is available.
        self.diff_canvas.cad_room = item.get("cad_room_data")
        self.diff_canvas.positions = list(ds.get("positions", []) or [])
        if "cad_room_data" in item:
            for widget in (self.diff_width, self.diff_length, self.diff_height):
                widget.setEnabled(False)
                widget.setToolTip(
                    "Controlled by the current Room Designer geometry.")
        else:
            self.diff_canvas.cad_room = None
            for widget in (self.diff_width, self.diff_length, self.diff_height):
                widget.setEnabled(True)

        self._calculate_current_diffuser()

    def _update_vcd_branch_result(self, item, cfm_each, diffuser_dp_inwg):
        """Show the estimated branch VCD loss without screening diffuser ΔP."""
        width_mm = float(self.diff_vcd_width_mm.value())
        height_mm = float(self.diff_vcd_height_mm.value())
        if width_mm == 0 and height_mm == 0:
            item.pop("vcd_selection", None)
            self.diff_vcd_result_lbl.clear()
            return
        item["vcd_duct_width_mm"] = width_mm
        item["vcd_duct_height_mm"] = height_mm
        try:
            from diffuser_calculator import (
                vcd_face_velocity_fpm,
                vcd_pressure_drop,
                vcd_select,
            )

            selected = vcd_select(width_mm, height_mm)
            velocity = vcd_face_velocity_fpm(cfm_each, width_mm, height_mm)
            damper_dp = vcd_pressure_drop(velocity)
            branch_dp = diffuser_dp_inwg + damper_dp
        except ValueError as exc:
            item["vcd_selection"] = {
                "success": False,
                "error": str(exc),
                "estimated": True,
            }
            self.diff_vcd_result_lbl.setText(
                f"<b>VCD:</b> {exc}")
            return
        result = {
            "success": True,
            "estimated": True,
            "quantity": selected.damper_count,
            "velocity_fpm": velocity,
            "dp_inwg": damper_dp,
            "branch_dp_inwg": branch_dp,
            "diffuser_dp_inwg": diffuser_dp_inwg,
            "nominal_width_mm": selected.nominal_width_mm,
            "nominal_height_mm": selected.nominal_height_mm,
            "casing_width_mm": selected.casing_width_mm,
            "casing_height_mm": selected.casing_height_mm,
            "blade_count": selected.blade_count,
            "drive_arm_x_mm": selected.drive_arm_x_mm,
            "warnings": list(selected.warnings),
        }
        item["vcd_selection"] = result
        warning = (
            "<br><b>Review:</b> " + "; ".join(selected.warnings)
            if selected.warnings else "")
        self.diff_vcd_result_lbl.setText(
            f"<b>Estimated VCD ΔP:</b> {damper_dp:.3f} in.wg at "
            f"{velocity:,.0f} fpm; diffuser ΔP {diffuser_dp_inwg:.3f}; "
            f"branch total {branch_dp:.3f} in.wg (not screened against "
            f"the diffuser max-ΔP limit)."
            + warning)

    def _on_vcd_dimensions_changed(self):
        sys_name = self.diff_sys_combo.currentText()
        if sys_name in self.cart:
            self.cart[sys_name]["vcd_duct_width_mm"] = (
                self.diff_vcd_width_mm.value())
            self.cart[sys_name]["vcd_duct_height_mm"] = (
                self.diff_vcd_height_mm.value())
            self._mark_project_dirty()
        self._calculate_current_diffuser()

    def _on_rvcd_inputs_changed(self):
        sys_name = self.diff_sys_combo.currentText()
        if sys_name in self.cart:
            item = self.cart[sys_name]
            item["rvcd_diameter_in"] = (
                self.diff_rvcd_diameter_in.value())
            item["rvcd_pressure_class"] = (
                self.diff_rvcd_pressure_class.currentText())
            self._mark_project_dirty()
        self._calculate_current_diffuser()

    def _update_return_accessories(self, item, return_cfm):
        from diffuser_calculator import access_door_select, rvcd_select

        try:
            door = access_door_select(return_cfm)
        except ValueError as exc:
            item["access_door_selection"] = {
                "success": False, "cfm": return_cfm, "error": str(exc)}
            self.diff_access_door_result_lbl.setText(
                f"<b>Access/transfer grille:</b> {exc}")
        else:
            door_data = {
                "success": True,
                "cfm": return_cfm,
                "width_in": door.width_in,
                "height_in": door.height_in,
                "size": door.size_label,
                "quantity": 1,
                "min_cfm": door.min_cfm,
                "max_cfm": door.max_cfm,
                "area_in2": door.area_in2,
                "blade_angle_deg": 45,
                "blade_pitch_mm": 19,
                "filter_optional_depth_in": 1,
                "notes": list(door.notes),
            }
            item["access_door_selection"] = door_data
            notes = (
                "<br><b>Review:</b> " + "; ".join(door.notes)
                if door.notes else "")
            self.diff_access_door_result_lbl.setText(
                f"<b>Access/transfer grille option:</b> "
                f"{door.size_label}&quot;, 1 × at {return_cfm:,.0f} CFM "
                f"(catalogue range {door.min_cfm}–{door.max_cfm} CFM); "
                "45° blades, 19 mm pitch, optional 1&quot; filter."
                + notes)

        diameter = float(self.diff_rvcd_diameter_in.value())
        pressure_class = self.diff_rvcd_pressure_class.currentText()
        item["rvcd_diameter_in"] = diameter
        item["rvcd_pressure_class"] = pressure_class
        if diameter <= 0:
            item.pop("rvcd_selection", None)
            self.diff_rvcd_result_lbl.clear()
            return
        try:
            selected = rvcd_select(diameter, return_cfm, pressure_class)
        except ValueError as exc:
            item["rvcd_selection"] = {
                "success": False, "error": str(exc)}
            self.diff_rvcd_result_lbl.setText(f"<b>RVCD:</b> {exc}")
            return
        rvcd_data = {
            "success": True,
            "pressure_class": selected.pressure_class,
            "diameter_in": selected.diameter_in,
            "frame_allowance_in": selected.frame_allowance_in,
            "overall_length_in": selected.overall_length_in,
            "velocity_fpm": selected.velocity_fpm,
            "dp_inwg": selected.pressure_drop_inwg,
            "leakage_cfm_at_1_inwg": selected.leakage_cfm_at_1_inwg,
            "estimated": True,
            "warning": selected.warning,
        }
        item["rvcd_selection"] = rvcd_data
        frame_text = (
            f"{selected.overall_length_in:.3f} in overall length"
            if selected.overall_length_in is not None
            else "frame allowance unavailable")
        warning = (
            "<br><b>Review:</b> " + selected.warning
            if selected.warning else "")
        self.diff_rvcd_result_lbl.setText(
            f"<b>Estimated {selected.pressure_class} RVCD:</b> "
            f'{selected.diameter_in:g}&quot;, {frame_text}; '
            f"{selected.velocity_fpm:,.0f} fpm, "
            f"ΔP≈{selected.pressure_drop_inwg:.3f} in.wg; "
            f"closed leakage≈{selected.leakage_cfm_at_1_inwg:.2f} CFM "
            "at 1 in.wg."
            + warning)

    def _cancel_diffuser_worker(self):
        worker = getattr(self, "_diffuser_worker", None)
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
        self._diffuser_generation = getattr(self, "_diffuser_generation", 0) + 1
        self._diffuser_calculation_pending = False
        self._diffuser_request_signature = None
        if hasattr(self, "diff_apply_fallback_btn"):
            self.diff_apply_fallback_btn.setEnabled(False)

    def _start_diffuser_worker(self, snapshot, sys_name, replace):
        """Start the single allowed diffuser worker for a prepared snapshot."""
        generation = self._diffuser_generation
        self._diffuser_request_signature = snapshot["input_signature"]
        self._diffuser_calculation_pending = True
        worker = DiffuserLayoutWorker(snapshot)
        self._diffuser_worker = worker
        self._track_thread(worker)
        worker.progress.connect(
            lambda value, token=generation, name=sys_name:
            self.status.setText(
                f"Calculating diffusers for {name}… {value}%")
            if (token == getattr(self, "_diffuser_generation", 0)
                and self.diff_sys_combo.currentText() == name
                and not self._shutdown_requested) else None)
        worker.result_ready.connect(
            lambda result, token=generation, name=sys_name, replace=replace:
            self._on_diffuser_worker_done(token, name, result, replace))
        worker.error.connect(
            lambda message, token=generation, name=sys_name:
            self._on_diffuser_worker_error(token, name, message))
        worker.start()

    def _invalidate_diffuser_fallback(self):
        """Invalidate review acceptance as soon as any input changes."""
        self._pending_diffuser_result = None
        self._diffuser_request_signature = None
        if hasattr(self, "diff_apply_fallback_btn"):
            self.diff_apply_fallback_btn.setEnabled(False)

    def _require_project_room_for_calculation(self, system_id, item):
        """Use legacy calculation only when the project has no canonical rooms."""
        if not self.project_room_service.has_rooms:
            return None
        canonical_id = str(item.get("canonical_room_id") or "").strip()
        if not canonical_id:
            raise ValueError(
                "A unified room registry is present. Explicitly associate this system with a canonical room before calculating.")
        room = self.project_room_service.require_ready_for_calculation(
            canonical_id, expected_system_id=str(system_id),
            expected_project_key=(
                str(Path(self._project_path).resolve()) if self._project_path else None),
        )
        layout = item.get("cad_room_data") or {}
        if layout and (
                layout.get("canonical_room_id") != room.room_id
                or layout.get("geometry_revision") != room.geometry_revision
                or layout.get("layout_stale")):
            raise ValueError(
                "The saved diffuser layout is stale or references a different canonical room/revision. Revalidate and redesign it before calculation.")
        return room

    def _calculate_p4_diffuser_for_system(self, sys_name):
        """Use the P4 allocation-based selector when this system has P4 inputs.

        Return ``(handled, result)`` so the legacy cart/geometry selector is
        retained only as a compatibility path for systems with no P4 allocations.
        """
        from integration.airflow_allocation import (
            AirflowAllocationRecord,
            resolve_room_allocation_records,
        )
        try:
            raw_allocations = resolve_room_allocation_records(
                getattr(self, "cart", {}) or {},
                getattr(self, "_p4_state", {}) or {},
                str(sys_name),
            )
        except (KeyError, TypeError, ValueError) as exc:
            self._show_p4_diffuser_error(sys_name, str(exc))
            return True, None
        if not raw_allocations:
            return False, None

        confirmed = tuple((getattr(self, "_confirmed_selections", {}) or {}).values())
        equipment_ids = {
            str(selection.equipment_id)
            for selection in confirmed
            if str(getattr(selection, "system_id", "")) == str(sys_name)
        }
        cart_item = self.cart.get(sys_name, {})
        for key in ("equipment_id", "selected_equipment_id"):
            value = cart_item.get(key)
            if value:
                equipment_ids.add(str(value))

        try:
            allocations = tuple(
                AirflowAllocationRecord.from_dict(record)
                for record in raw_allocations
            )
        except (KeyError, TypeError, ValueError) as exc:
            # A malformed P4 record must not silently fall back to an unrelated
            # legacy airflow calculation for the selected system.
            matching_payload = any(
                isinstance(record, dict)
                and (
                    str(record.get("system_id") or "") == str(sys_name)
                    or str(record.get("equipment_id") or "") in equipment_ids
                )
                for record in raw_allocations
            )
            if matching_payload:
                self._show_p4_diffuser_error(sys_name, str(exc))
                return True, None
            return False, None

        target_allocations = tuple(
            allocation for allocation in allocations
            if allocation.system_id == str(sys_name)
            or (not allocation.system_id
                and allocation.equipment_id in equipment_ids)
        )
        if not target_allocations:
            return False, None

        self._cancel_diffuser_worker()
        self._invalidate_diffuser_fallback()
        try:
            from integration.duct_network_integration import run_room_diffuser_selection

            all_allocations = allocations
            context = self._equipment_context()
            family = {
                "Circular (CCD)": "CCD-supply",
                "Square 4-way (4SCD)": "4SCD",
                "Square 3-way (3SCD)": "3SCD",
            }.get(self.diff_type_combo.currentText())
            if family is None:
                raise ValueError(
                    f"No P4 diffuser family maps to {self.diff_type_combo.currentText()!r}.")
            max_nc_value = float(self.diff_max_nc.value())
            max_nc = max_nc_value if max_nc_value > 0 else None
            from integration.p4_dependency_coordinator import invalidate_for_diffuser_change

            for allocation in target_allocations:
                invalidate_for_diffuser_change(
                    context,
                    self._p4_state,
                    room_id=allocation.project_room_id,
                    reason=(
                        "P4 diffuser selection is being recalculated for "
                        f"canonical room {allocation.project_room_id}."
                    ),
                    source_value={
                        "system_id": allocation.system_id,
                        "allocation_revision": allocation.allocation_revision,
                    },
                )
            self.duct_design_page.set_project_network_state(self._p4_state, self.project_relationships)
            self._mark_project_dirty()
            results = []
            for allocation in target_allocations:
                results.append(run_room_diffuser_selection(
                    context,
                    allocation,
                    all_allocations=all_allocations,
                    room_required_airflow_cfm=(
                        allocation.room_required_airflow_cfm),
                    family=family,
                    max_nc=max_nc,
                    max_pressure_drop_inwg=float(self.diff_max_dp.value()),
                ))
        except (KeyError, TypeError, ValueError, IndexError, RuntimeError) as exc:
            self._show_p4_diffuser_error(sys_name, str(exc))
            return True, None

        from integration.p4_dependency_coordinator import record_p4_diffuser_result

        for result in results:
            record_p4_diffuser_result(self._p4_state, result)
        self.duct_design_page.set_project_network_state(self._p4_state, self.project_relationships)
        total_quantity = sum(result.diffuser_result.quantity for result in results)
        total_allocated = sum(result.allocated_room_airflow_cfm for result in results)
        models = {result.diffuser_result.model_id for result in results}
        sizes = {result.diffuser_result.neck_size for result in results}
        pressure_drops = {
            result.diffuser_result.pressure_drop_inwg for result in results
        }
        nc_values = {result.diffuser_result.nc_numeric for result in results}
        model_summary = next(iter(models)) if len(models) == 1 else "Multiple P4 selections"
        size_summary = next(iter(sizes)) if len(sizes) == 1 else "Multiple sizes"
        room_lines = []
        for room_result in results:
            selected = room_result.diffuser_result
            line = (
                f"{room_result.project_room_id}: {selected.quantity} × "
                f"{selected.model_id} at "
                f"{room_result.allocated_room_airflow_cfm:,.0f} allocated CFM "
                f"({selected.airflow_per_diffuser_cfm:,.0f} CFM each); "
                f"catalog ΔP {selected.pressure_drop_inwg if selected.pressure_drop_inwg is not None else '—'} "
                f"in.wg; NC {selected.nc_numeric if selected.nc_numeric is not None else '—'}"
            )
            screening = selected.candidate.get("air_distribution_screening", {})
            if screening.get("status") == "screened":
                throws_ft = screening.get("throw_zone3_ft_by_terminal_velocity_fpm", {})
                if screening.get("mounting_height_m") is not None:
                    line += f"; mounting height {screening['mounting_height_m']:.2f} m"
                if screening.get("room_span_m") is not None:
                    line += f"; room bounding span {screening['room_span_m']:.2f} m"
                line += (
                    f"; ASHRAE Zone 3 screening T50/T100/T150 = "
                    f"{throws_ft.get('50.0', float('nan')):.1f}/"
                    f"{throws_ft.get('100.0', float('nan')):.1f}/"
                    f"{throws_ft.get('150.0', float('nan')):.1f} ft"
                )
                if screening.get("catalog_height_airflow_status") == "above_transcribed_limit":
                    line += "; ceiling-height airflow exceeds unverified catalog page-5 advisory"
            else:
                line += f"; ASHRAE screening: {screening.get('status', 'unavailable')}"
            alternatives = selected.candidate.get(
                "air_distribution_screening_alternatives", [])
            alternative_labels = []
            for alternative in alternatives[:3]:
                alternative_screen = alternative.get("screening", {})
                if alternative_screen.get("status") == "screened":
                    t100 = alternative_screen.get(
                        "throw_zone3_ft_by_terminal_velocity_fpm", {}).get("100.0")
                    if t100 is not None:
                        alternative_labels.append(
                            f"{alternative.get('model_id')} "
                            f"({alternative.get('quantity')} ×, "
                            f"{alternative.get('airflow_per_diffuser_cfm', 0):.0f} CFM each, "
                            f"T100 {t100:.1f} ft)"
                        )
                else:
                    alternative_labels.append(
                        f"{alternative.get('model_id')} "
                        f"({alternative_screen.get('status', 'unavailable')})"
                    )
            if alternative_labels:
                line += "; evaluated options: " + ", ".join(alternative_labels)
            room_lines.append(line)
        item = self.cart[sys_name]
        item["diffuser_selection"] = {
            "success": True,
            "status": "p4_catalog_selected",
            "calculation_source": "P4",
            "engineering_compliant": None,
            "model": model_summary,
            "size": size_summary or "—",
            "qty": total_quantity,
            "cfm_each": total_allocated / total_quantity if total_quantity else 0.0,
            "v_fpm": 0.0,
            "dp_inwg": next(iter(pressure_drops)) if len(pressure_drops) == 1 else None,
            "nc": next(iter(nc_values)) if len(nc_values) == 1 else None,
            "t50_ft": 0.0,
            "positions": [],
            "warnings": [
                "P4 includes generic ASHRAE Zone 3 throw screening only; actual jet trajectory, "
                "spatial placement, and ADPI still require separate validation."
            ] + [warning for result in results
                 for warning in (
                     result.diffuser_result.warnings
                     + tuple(result.diffuser_result.candidate.get(
                         "air_distribution_screening", {}).get("warnings", ()))
                 )],
            "errors": [],
            "p4_room_results": [result.to_dict() for result in results],
            "room_w_ft": float(self.diff_width.value()),
            "room_l_ft": float(self.diff_length.value()),
            "room_h_ft": float(self.diff_height.value()),
            "type_label": self.diff_type_combo.currentText(),
            "max_nc": max_nc,
            "max_dp": float(self.diff_max_dp.value()),
        }
        self.diff_model_name.setText(
            f"P4 catalog selection: {total_quantity} diffuser(s) across "
            f"{len(results)} room(s)")
        self.diff_metrics_lbl.setText(
            "<b>P4 allocation-based diffuser selection</b><br>"
            + "<br>".join(room_lines)
            + "<br><b>ASHRAE throw values are screening estimates only; actual jet trajectory, spatial layout and ADPI are not calculated.</b>")
        self._populate_diffuser_candidate_choices([], 0)
        for name in ("diff_qty_minus_btn", "diff_qty_plus_btn"):
            button = getattr(self, name, None)
            if button is not None:
                button.setEnabled(False)
        self.diff_apply_fallback_btn.setEnabled(False)
        self._set_diffuser_canvas_data(
            max(float(self.diff_width.value()), 1.0),
            max(float(self.diff_length.value()), 1.0), [], 0.0,
            "P4 catalog selection")
        self._mark_project_dirty()
        self._render_diffusers_summary_table()
        self.status.setText(
            f"P4 diffuser selection saved for {sys_name}; spatial layout review remains required.")
        return True, results

    def _show_p4_diffuser_error(self, sys_name, message):
        item = self.cart.get(sys_name)
        if item is not None:
            item["diffuser_selection"] = {
                "success": False,
                "status": "p4_calculation_error",
                "calculation_source": "P4",
                "errors": [message],
            }
        if hasattr(self, "diff_model_name"):
            self.diff_model_name.setText("P4 diffuser selection failed")
        if hasattr(self, "diff_metrics_lbl"):
            self.diff_metrics_lbl.setText(message)
        if hasattr(self, "diff_apply_fallback_btn"):
            self.diff_apply_fallback_btn.setEnabled(False)
        self.status.setText(f"P4 diffuser calculation blocked for {sys_name}: {message}")
        if hasattr(self, "_render_diffusers_summary_table"):
            self._render_diffusers_summary_table()

    def _calculate_current_diffuser(self, *, replace_invalid_saved_layout=False,
                                    _from_worker=False):
        """Schedule expensive diffuser work, then apply results on the GUI thread."""
        if _from_worker:
            return self._calculate_current_diffuser_sync(
                replace_invalid_saved_layout=replace_invalid_saved_layout)
        self._invalidate_diffuser_fallback()
        self._clear_diffuser_candidate_choices()
        if hasattr(self, "diff_model_name"):
            self.diff_model_name.setText(
                f"Calculating diffusers for {self.diff_sys_combo.currentText()}…")
        if hasattr(self, "diff_metrics_lbl"):
            self.diff_metrics_lbl.setText(
                "Candidate metrics are being recalculated for the active system.")
        if hasattr(self, "diff_rationale_lbl"):
            self.diff_rationale_lbl.setText("")
        for name in ("diff_qty_minus_btn", "diff_qty_plus_btn"):
            button = getattr(self, name, None)
            if button is not None:
                button.setEnabled(False)
        sys_name = self.diff_sys_combo.currentText()
        if not sys_name or sys_name not in self.cart:
            self._diffuser_calculation_pending = False
            return
        p4_handled, p4_result = self._calculate_p4_diffuser_for_system(sys_name)
        if p4_handled:
            return p4_result
        item = self.cart[sys_name]
        try:
            self._require_project_room_for_calculation(sys_name, item)
        except (KeyError, TypeError, ValueError) as exc:
            item["diffuser_selection"] = {
                "success": False, "status": "approval_gate_rejected",
                "errors": [str(exc)]}
            self.status.setText(f"Diffuser calculation blocked: {exc}")
            self._render_diffusers_summary_table()
            return
        from airflow_utils import design_airflow_cfm
        from diffuser_calculator import ft_to_m
        from room_geometry import RoomGeometry

        cfm = design_airflow_cfm(item)
        sensible = float(item.get("sensible_btu") or 0)
        app_map = {
            "Office (Private)": "office_priv", "Office (Open Plan)": "office_open",
            "Conference / Meeting": "conference", "Classroom": "classroom",
            "Hospital / Clinic": "hospital", "Residential": "residential",
            "Retail / Showroom": "retail", "Industrial": "industrial",
            "Server Room": "server_room",
        }
        app_key = app_map.get(self.diff_app_combo.currentText(), "office_priv")
        cad_room = item.get("cad_room_data")
        if cad_room is not None:
            try:
                geometry = RoomGeometry.from_dict(cad_room)
            except (KeyError, TypeError, ValueError, IndexError):
                geometry = None
        else:
            geometry = RoomGeometry.from_vertices(
                [(0, 0), (ft_to_m(self.diff_width.value()), 0),
                 (ft_to_m(self.diff_width.value()), ft_to_m(self.diff_length.value())),
                 (0, ft_to_m(self.diff_length.value()))], ft_to_m(self.diff_height.value()))
        if (geometry is None or not geometry.is_valid or cfm <= 0):
            result = self._calculate_current_diffuser_sync(
                replace_invalid_saved_layout=replace_invalid_saved_layout)
            if getattr(self, "_diffuser_auto_active", False):
                selection = self.cart[sys_name].get("diffuser_selection", {})
                if not selection.get("success", False):
                    detail = "; ".join(selection.get("errors", []))
                    self._diffuser_auto_failures.append(
                        f"{sys_name}: {detail or selection.get('status', 'selection failed')}")
                self._auto_select_next_diffuser()
            return result

        previous = item.get("diffuser_selection") or {}
        selected_index = int(previous.get("selected_option_index", 0) or 0)
        selected_key = previous.get("selected_option_key")
        max_nc_value = self.diff_max_nc.value()
        snapshot = {
            "vertices": tuple(tuple(point) for point in geometry.vertices),
            "height_m": geometry.height_m,
            "cfm": cfm,
            "sensible_load_btuh": sensible if sensible > 0 else None,
            "app_key": app_key,
            "type_label": self.diff_type_combo.currentText(),
            "max_nc": max_nc_value if max_nc_value > 0 else None,
            "max_dp": self.diff_max_dp.value(),
            "selected_option_index": selected_index,
            "selected_option_key": selected_key,
        }
        from diffuser_calculator import selection_input_signature
        snapshot["input_signature"] = selection_input_signature(
            cfm, sensible if sensible > 0 else None,
            {"vertices": [list(point) for point in geometry.vertices],
             "height_m": geometry.height_m},
            snapshot["type_label"], snapshot["app_key"],
            snapshot["max_nc"], snapshot["max_dp"], selected_index,
            selected_key)
        self._cancel_diffuser_worker()
        previous = getattr(self, "_diffuser_worker", None)
        if previous is not None and previous.isRunning():
            self._pending_diffuser_request = (
                snapshot, sys_name, replace_invalid_saved_layout)
            self._diffuser_request_signature = snapshot["input_signature"]
            self._diffuser_calculation_pending = True
            self.status.setText(
                f"Waiting for the previous diffuser calculation for {sys_name}…")
            return
        self._start_diffuser_worker(
            snapshot, sys_name, replace_invalid_saved_layout)

    def _on_diffuser_worker_done(self, generation, sys_name, result, replace):
        if self._shutdown_requested:
            return
        if generation != getattr(self, "_diffuser_generation", 0):
            return
        if sys_name not in self.cart or self.diff_sys_combo.currentText() != sys_name:
            return
        if not isinstance(result, dict) or result.get("input_signature") is None:
            return
        from diffuser_calculator import selection_signatures_match
        if not selection_signatures_match(
                result.get("input_signature"),
                getattr(self, "_diffuser_request_signature", None)):
            return
        self._pending_diffuser_result = result
        self._diffuser_calculation_pending = False
        self._calculate_current_diffuser_sync(
            replace_invalid_saved_layout=replace, precomputed=result)
        if getattr(self, "_diffuser_auto_active", False):
            selection = self.cart[sys_name].get("diffuser_selection", {})
            if not selection.get("success", False):
                detail = "; ".join(selection.get("errors", []))
                self._diffuser_auto_failures.append(
                    f"{sys_name}: {detail or selection.get('status', 'selection failed')}")
            self._auto_select_next_diffuser()

    def _on_diffuser_worker_error(self, generation, sys_name, message):
        if self._shutdown_requested:
            return
        if generation != getattr(self, "_diffuser_generation", 0):
            return
        if sys_name not in self.cart:
            return
        system_combo = getattr(self, "diff_sys_combo", None)
        if system_combo is not None and system_combo.currentText() != sys_name:
            return
        self._diffuser_calculation_pending = False
        self._diffuser_request_signature = None
        self._diffuser_quantity_option_keys = set()
        for name in ("diff_qty_minus_btn", "diff_qty_plus_btn"):
            button = getattr(self, name, None)
            if button is not None:
                button.setEnabled(False)
        if hasattr(self, "diff_apply_fallback_btn"):
            self.diff_apply_fallback_btn.setEnabled(False)
        if sys_name in self.cart:
            self.cart[sys_name]["diffuser_selection"] = {
                "success": False, "status": "calculation_error", "errors": [message]}
        self.status.setText(f"Diffuser calculation failed for {sys_name}: {message}")
        if getattr(self, "_diffuser_auto_active", False):
            self._diffuser_auto_failures.append(f"{sys_name}: {message}")
            self._auto_select_next_diffuser()

    def _calculate_current_diffuser_sync(self, *, replace_invalid_saved_layout=False,
                                         precomputed=None):
        """Apply a diffuser calculation using worker results on the GUI thread."""
        self._diffuser_calculation_pending = False
        sys_name = self.diff_sys_combo.currentText()
        if not sys_name or sys_name not in self.cart:
            if hasattr(self, "diff_apply_fallback_btn"):
                self.diff_apply_fallback_btn.setEnabled(False)
            return
        p4_handled, p4_result = self._calculate_p4_diffuser_for_system(sys_name)
        if p4_handled:
            return p4_result
        item = self.cart[sys_name]
        try:
            self._require_project_room_for_calculation(sys_name, item)
        except (KeyError, TypeError, ValueError) as exc:
            item["diffuser_selection"] = {
                "success": False, "status": "approval_gate_rejected",
                "errors": [str(exc)]}
            self.status.setText(f"Diffuser calculation blocked: {exc}")
            self._render_diffusers_summary_table()
            return None
        previous_selection = item.get("diffuser_selection") or {}
        from airflow_utils import (
            design_airflow_cfm,
            normalize_airflow_fields,
        )
        normalize_airflow_fields(item)
        cfm = design_airflow_cfm(item)
        sensible = float(item.get("sensible_btu") or 0)
        sensible_load_btuh = sensible if sensible > 0 else None
        from diffuser_calculator import (
            ADPI_BANDS,
            APPLICATION_NC,
            DiffuserLayoutResult,
            ach,
            diffuser_face_half_extent_m,
            evaluate_layout,
            evaluation_catalog_for_saved_layout,
            ft_to_m,
            get_catalog,
            is_fully_compliant,
            m2_to_ft2,
            m_to_ft,
            option_key,
            rank_options,
            room_layout_from_geometry,
            select_layout_for_geometry,
            select_return_diffusers,
            selection_input_signature,
            selection_signatures_match,
        )
        from room_geometry import RoomGeometry

        app_map = {
            "Office (Private)": "office_priv", "Office (Open Plan)": "office_open",
            "Conference / Meeting": "conference", "Classroom": "classroom",
            "Hospital / Clinic": "hospital", "Residential": "residential",
            "Retail / Showroom": "retail", "Industrial": "industrial",
            "Server Room": "server_room",
        }
        app_key = app_map.get(self.diff_app_combo.currentText(), "office_priv")
        type_label = self.diff_type_combo.currentText()
        catalog = get_catalog(type_label)
        max_nc_val = self.diff_max_nc.value()
        max_nc = max_nc_val if max_nc_val > 0 else None
        max_dp = self.diff_max_dp.value()
        return_cfm = self.diff_return_cfm.value()
        item["return_cfm"] = return_cfm

        cad_room = item.get("cad_room_data")
        for widget in (self.diff_width, self.diff_length, self.diff_height):
            widget.setEnabled(cad_room is None)
        geometry_error = None
        if cad_room is not None:
            try:
                geometry = RoomGeometry.from_dict(cad_room)
            except (KeyError, TypeError, ValueError, IndexError) as exc:
                geometry = RoomGeometry.from_vertices([], 0, closed=False)
                geometry_error = str(exc)
            self.diff_width.setEnabled(False)
            self.diff_length.setEnabled(False)
            if geometry.is_valid:
                min_x, max_x, min_y, max_y = geometry.bounding_box
                w_ft, l_ft = m_to_ft(max_x - min_x), m_to_ft(max_y - min_y)
                h_ft = m_to_ft(geometry.height_m)
            else:
                w_ft = l_ft = h_ft = 0.0
        else:
            self.diff_width.setEnabled(True)
            self.diff_length.setEnabled(True)
            w_ft, l_ft, h_ft = (
                self.diff_width.value(), self.diff_length.value(),
                self.diff_height.value())
            geometry = RoomGeometry.from_vertices(
                [(0, 0), (ft_to_m(w_ft), 0),
                 (ft_to_m(w_ft), ft_to_m(l_ft)), (0, ft_to_m(l_ft))],
                ft_to_m(h_ft))

        try:
            return_selection = select_return_diffusers(
                return_cfm, application=app_key, max_nc=max_nc,
                max_dp=max_dp, ceiling_height_ft=h_ft,
                floor_area_ft2=(
                    m2_to_ft2(geometry.area_m2) if geometry.is_valid
                    else None))
        except ValueError as exc:
            item["return_diffuser_selection"] = {
                "success": False, "error": str(exc), "cfm": return_cfm}
            self.diff_return_result_lbl.setText(
                f"<b>Return diffuser:</b> No compliant selection — {exc}")
        else:
            return_data = {
                "success": True,
                "model": f"RETURN-CCD-{return_selection.size_in}",
                "quantity": return_selection.quantity,
                "size": f'{return_selection.size_in}"',
                "cfm_each": return_selection.cfm_each,
                "velocity_fpm": return_selection.velocity_fpm,
                "dp_inwg": return_selection.pressure_drop_inwg,
                "nc": return_selection.nc,
                "nc_label": return_selection.nc_label,
                "cfm": return_cfm,
                "warnings": list(return_selection.warnings),
            }
            item["return_diffuser_selection"] = return_data
            return_warning = (
                "<br><b>Review:</b> "
                + "<br>".join(return_selection.warnings)
                if return_selection.warnings else "")
            self.diff_return_result_lbl.setText(
                f"<b>Return CCD:</b> {return_selection.quantity} × "
                f'{return_selection.size_in}" — '
                f"{return_selection.cfm_each:,.0f} CFM each, "
                f"{return_selection.velocity_fpm:,.0f} fpm, "
                f"ΔP {return_selection.pressure_drop_inwg:.3f} in.wg, "
                f"NC {return_selection.nc_label} (no throw)"
                + return_warning)
        if hasattr(self, "diff_access_door_result_lbl"):
            self._update_return_accessories(item, return_cfm)

        saved_option_index = previous_selection.get("selected_option_index")
        try:
            selected_option_index = (
                int(saved_option_index)
                if saved_option_index is not None
                and not isinstance(saved_option_index, bool) else -1
            )
        except (TypeError, ValueError, OverflowError):
            selected_option_index = -1
        selected_option_key = previous_selection.get("selected_option_key")
        saved_layout_errors = list(
            (cad_room or {}).get("layout_validation_errors", []))
        ranked_candidates = []
        if geometry.is_valid and cfm > 0:
            ranked_candidates = (
                list(precomputed.get("ranked_candidates", []))
                if precomputed is not None else rank_options(
                    cfm, application=app_key, catalog=catalog,
                    max_nc=max_nc, max_dp_inwg=max_dp,
                    room=room_layout_from_geometry(geometry),
                    sensible_load_btuh=sensible_load_btuh, top=8))
            if precomputed is not None:
                self._diffuser_quantity_option_keys = set(
                    precomputed.get("quantity_option_keys", []))
            selected_candidate = (
                precomputed.get("selected_candidate")
                if precomputed is not None else None)
            if selected_candidate is not None:
                selected_key = option_key(selected_candidate)
                if all(option_key(option) != selected_key
                       for option in ranked_candidates):
                    ranked_candidates.append(selected_candidate)
                if not selected_option_key and selected_option_index < 0:
                    # A precomputed selected candidate is an explicit identity,
                    # unlike an implicit fallback to candidate zero.
                    selected_option_key = selected_key
            if ranked_candidates:
                if selected_option_key:
                    selected_option_index = next(
                        (index for index, option in enumerate(ranked_candidates)
                         if option_key(option) == selected_option_key),
                        -1,
                    )
                elif 0 <= selected_option_index < len(ranked_candidates):
                    # Legacy projects without a stable key may retain a valid
                    # saved index, but an out-of-range index is not index zero.
                    selected_option_index = selected_option_index
                else:
                    selected_option_index = -1

                if selected_option_index < 0:
                    self._populate_diffuser_candidate_choices(
                        ranked_candidates, None)
                    self.status.setText(
                        "Saved diffuser selection is STALE. Choose a candidate "
                        "again; no replacement was selected automatically.")
                else:
                    selected_option_key = option_key(
                        ranked_candidates[selected_option_index])
                    self._populate_diffuser_candidate_choices(
                        ranked_candidates, selected_option_index)
            else:
                selected_option_index = -1
                self._populate_diffuser_candidate_choices([], 0)
        else:
            self._populate_diffuser_candidate_choices([], 0)
        if cad_room is not None:
            saved_diffusers = cad_room.get("diffusers", []) or []
            face_half_extent_m = None
            detected_identity_error = (
                "Saved diffuser layout has no matching selected diffuser "
                "identity; choose a candidate again before applying."
                if saved_diffusers and selected_option_index < 0 else None
            )
            if saved_diffusers and geometry.is_valid:
                selected_candidate = (
                    ranked_candidates[selected_option_index]
                    if ranked_candidates and 0 <= selected_option_index < len(ranked_candidates)
                    else None)
                if selected_candidate is not None:
                    face_half_extent_m = diffuser_face_half_extent_m(
                        selected_candidate)

            if saved_diffusers:
                detected_layout_errors = []
                if detected_identity_error:
                    detected_layout_errors.append(detected_identity_error)
                if not geometry.is_valid:
                    detected_layout_errors.append(
                        "Saved diffuser layout cannot be verified because "
                         "room geometry is invalid."
                    )
                else:
                    from placement_engine import (
                        DEFAULT_MIN_SPACING_M,
                        EPSILON,
                        validate_diffuser_layout,
                    )

                    saved_positions = []
                    for index, diffuser in enumerate(saved_diffusers):
                        tag = f"D{index + 1}"
                        try:
                            tag = str(diffuser.get("tag") or tag)
                            position = (
                                float(diffuser["x_m"]),
                                float(diffuser["y_m"]),
                            )
                        except (AttributeError, KeyError, TypeError, ValueError):
                            detected_layout_errors.append(
                                f"{tag}: saved diffuser has malformed coordinates.")
                            continue
                        saved_positions.append((tag, position))
                        validation = validate_diffuser_layout(
                            geometry, [position],
                            face_half_extent_m=face_half_extent_m)
                        if not validation.valid:
                            detected_layout_errors.append(
                                f"{tag}: {validation.reason}")
                        detected_layout_errors.extend(validation.limitations)

                    for index, (tag_a, position_a) in enumerate(saved_positions):
                        for tag_b, position_b in saved_positions[index + 1:]:
                            distance = math.hypot(
                                position_a[0] - position_b[0],
                                position_a[1] - position_b[1])
                            if distance < DEFAULT_MIN_SPACING_M - EPSILON:
                                detected_layout_errors.append(
                                    f"{tag_a} and {tag_b} are closer than the "
                                    f"{DEFAULT_MIN_SPACING_M:.3f} m minimum "
                                    "center spacing.")

                saved_layout_errors = list(dict.fromkeys(
                    saved_layout_errors + detected_layout_errors))
                if saved_layout_errors:
                    cad_room["layout_validation_errors"] = list(
                        saved_layout_errors)
                    cad_room["layout_stale"] = True
        if cad_room is not None and saved_layout_errors:
            cad_room["layout_validation_errors"] = list(saved_layout_errors)
            cad_room["layout_stale"] = True
            if not geometry.is_valid or not replace_invalid_saved_layout:
                retained_positions = []
                if geometry.is_valid:
                    for diffuser in cad_room.get("diffusers", []):
                        try:
                            x_m = float(diffuser["x_m"])
                            y_m = float(diffuser["y_m"])
                        except (KeyError, TypeError, ValueError):
                            continue
                        if math.isfinite(x_m) and math.isfinite(y_m):
                            retained_positions.append(
                                (m_to_ft(x_m), m_to_ft(y_m)))
                self.diff_model_name.setText("Saved diffuser layout needs review")
                self.diff_metrics_lbl.setText(
                    "<b>Saved diffuser coordinates were not replaced.</b><br>"
                    + "<br>".join(saved_layout_errors))
                self.diff_apply_fallback_btn.setEnabled(False)
                if hasattr(self, "diff_recalc_btn"):
                    self.diff_recalc_btn.setText("Re-place diffusers")
                    self.diff_recalc_btn.setEnabled(geometry.is_valid)
                self._set_diffuser_canvas_data(
                    max(w_ft, 1.0), max(l_ft, 1.0), retained_positions,
                    0.0, "", cad_room=cad_room,
                    geometry=geometry if geometry.is_valid else None)
                self.status.setText(
                    f"Diffuser layout for {sys_name} needs review.")
                selection_metadata = {
                    key: previous_selection[key]
                    for key in (
                        "app_key", "type_label", "max_nc", "max_dp",
                        "room_w_ft", "room_l_ft", "room_h_ft",
                    )
                    if key in previous_selection
                }
                item["diffuser_selection"] = {
                    **selection_metadata,
                    "success": False,
                    "status": "invalid_saved_layout",
                    "layout_stale": True,
                    "required_cfm": cfm,
                    "errors": saved_layout_errors,
                }
                self._mark_project_dirty()
                self._render_diffusers_summary_table()
                return

        if hasattr(self, "diff_recalc_btn"):
            self.diff_recalc_btn.setText("🔄 Recalculate")
            self.diff_recalc_btn.setEnabled(True)
        geometry_signature = {
            "vertices": [list(point) for point in geometry.vertices],
            "height_m": geometry.height_m,
        }
        input_signature = selection_input_signature(
            cfm, sensible_load_btuh, geometry_signature, type_label,
            app_key, max_nc, max_dp, selected_option_index,
            selected_option_key)
        self.diff_apply_fallback_btn.setEnabled(False)
        cached_layout = None
        saved_diffusers = (cad_room.get("diffusers", []) or []
                           if cad_room is not None else [])
        previous_signature = previous_selection.get("input_signature")
        same_selection_inputs = selection_signatures_match(
            previous_signature, input_signature)
        if (cad_room is not None and saved_diffusers
                and not saved_layout_errors
                and not replace_invalid_saved_layout
                and same_selection_inputs):
            saved_positions_m = [
                (float(diffuser["x_m"]), float(diffuser["y_m"]))
                for diffuser in saved_diffusers
            ]
            saved_positions_ft = [
                (m_to_ft(x), m_to_ft(y)) for x, y in saved_positions_m]
            evaluation_catalog = evaluation_catalog_for_saved_layout(
                catalog,
                (ranked_candidates[selected_option_index]
                 if ranked_candidates
                 and 0 <= selected_option_index < len(ranked_candidates)
                 else None),
                len(saved_positions_ft))
            evaluated, _ = evaluate_layout(
                cfm, positions_ft=saved_positions_ft,
                room=room_layout_from_geometry(geometry),
                application=app_key, catalog=evaluation_catalog,
                max_nc=max_nc,
                max_dp_inwg=max_dp, sensible_load_btuh=sensible_load_btuh)
            configured_nc = (
                max_nc if max_nc is not None and max_nc > 0
                else APPLICATION_NC.get(app_key, 35))
            compliant = is_fully_compliant(evaluated, configured_nc)
            cached_layout = DiffuserLayoutResult(
                success=compliant, geometry=geometry,
                requested_quantity=len(saved_positions_ft),
                recommended_quantity=len(saved_positions_ft),
                placed_quantity=len(saved_positions_ft),
                required_cfm=cfm, actual_total_cfm=cfm,
                selected_model=evaluated, positions_m=saved_positions_m,
                positions_ft=saved_positions_ft, performance=evaluated,
                wall_clearance_ok=True, spacing_ok=True,
                failure_kind=None if compliant else "no_fully_compliant_option",
                fallback_available=not compliant,
                warnings=list(evaluated.warnings),
                errors=[] if compliant else [
                    "Saved diffuser positions require review against current selection criteria."])
        if not geometry.is_valid:
            layout = None
            failure_kind = "invalid_geometry"
            errors = geometry.validate()
            if geometry_error:
                errors.insert(0, geometry_error)
        elif cfm <= 0:
            layout = None
            failure_kind = "airflow_infeasible"
            errors = ["Required airflow must be greater than zero."]
        elif cached_layout is not None:
            layout = cached_layout
            failure_kind = layout.failure_kind
            errors = list(layout.errors)
        elif precomputed is not None:
            layout = precomputed["layout"]
            failure_kind = layout.failure_kind
            errors = list(layout.errors)
        else:
            layout = select_layout_for_geometry(
                geometry, cfm, application=app_key, catalog=catalog,
                max_nc=max_nc, max_dp_inwg=max_dp,
                sensible_load_btuh=sensible_load_btuh,
                selected_option_index=selected_option_index,
                selected_option_key=selected_option_key)
            failure_kind = layout.failure_kind
            errors = list(layout.errors)

        if layout is None or not layout.success:
            fallback = bool(
                layout is not None and layout.fallback_available
                and layout.performance is not None)
            fallback_selection = layout.performance if fallback else None
            fallback_positions_ft = (
                list(layout.positions_ft) if fallback else [])
            fallback_positions_m = (
                list(layout.positions_m) if fallback else [])
            fallback_warnings = list(layout.warnings) if fallback else []
            fallback_data = {}
            orientation_records = []
            orientation_warnings = []
            if fallback_selection is not None:
                from diffuser_calculator import diffuser_orientation_records
                orientation_records = diffuser_orientation_records(
                    geometry, fallback_positions_m, fallback_selection)
                orientation_warnings = [
                    warning for record in orientation_records
                    for warning in record.get("warnings", [])]
                configured_nc = (
                    max_nc if max_nc is not None and max_nc > 0
                    else APPLICATION_NC.get(app_key, 35))
                table4_ok = not any(
                    "CFM/diffuser exceeds Table 4" in warning or warning.startswith(("Supply ΔT ", "Neck velocity "))
                    for warning in fallback_warnings)
                pressure_ok = fallback_selection.pressure_ok
                fallback_data = {
                    "model": fallback_selection.model,
                    "size": fallback_selection.size_label,
                    "qty": layout.placed_quantity,
                    "cfm_each": fallback_selection.cfm_per_unit,
                    "v_fpm": fallback_selection.neck_velocity_fpm,
                    "dp_inwg": fallback_selection.pressure_drop_inwg,
                    "nc": fallback_selection.nc_estimated,
                    "t50_ft": fallback_selection.throw_t50_ft,
                    "t100_ft": fallback_selection.throw_t100_ft,
                    "ach": ach(cfm, room_layout_from_geometry(geometry)),
                    "adpi_pass": fallback_selection.adpi_ok,
                    "adpi_val": fallback_selection.adpi_ratio,
                    "adpi_val_min": fallback_selection.adpi_ratio_min,
                    "delta_t_f": fallback_selection.delta_t_f,
                    "delta_t_limit_f": fallback_selection.delta_t_limit_f,
                    "rationale": dict(fallback_selection.rationale),
                    "positions": fallback_positions_ft,
                    "positions_m": fallback_positions_m,
                    "orientations": orientation_records,
                    "orientation_warnings": orientation_warnings,
                    "fallback_available": True,
                    "fallback_accepted": False,
                    "engineering_compliant": False,
                    "fallback_criteria": {
                        "catalog_ok": fallback_selection.rationale.get(
                            "catalog_valid", not any(
                                warning.startswith("Neck velocity ")
                                for warning in fallback_warnings)),
                        "t50_l_ok": fallback_selection.adpi_ok,
                        "table4_ok": fallback_selection.rationale.get(
                            "table4_airflow_compliant", table4_ok),
                        "pressure_ok": fallback_selection.rationale.get(
                            "pressure_ok", pressure_ok),
                        "nc_ok": fallback_selection.rationale.get(
                            "noise_compliant",
                            fallback_selection.nc_estimated <= configured_nc),
                    },
                }
            selection_data = {
                "success": False, "status": failure_kind or "infeasible",
                "fallback_failure_kind": failure_kind if fallback else None,
                "requested_quantity": (
                    layout.requested_quantity if layout else 0),
                "recommended_quantity": (
                    layout.recommended_quantity if layout else 0),
                "required_cfm": cfm,
                "actual_total_cfm": layout.actual_total_cfm if fallback else 0.0,
                "placed_quantity": layout.placed_quantity if fallback else 0,
                "errors": errors,
                "warnings": fallback_warnings,
                **fallback_data,
                "geometry_signature": geometry_signature,
                "input_signature": input_signature,
                "layout_stale": cad_room is not None,
                "room_w_ft": w_ft, "room_l_ft": l_ft, "room_h_ft": h_ft,
                "app_key": app_key, "type_label": type_label,
                "selected_option_index": selected_option_index,
                "selected_option_key": selected_option_key,
                "max_nc": max_nc_val, "max_dp": max_dp,
                "is_cad": cad_room is not None,
                "fallback_available": fallback,
                "fallback_accepted": False,
                "engineering_compliant": False if fallback else None,
                "compliant_alternatives": (
                    list(layout.compliant_alternatives) if layout else []),
                "orientations": orientation_records,
                "orientation_warnings": orientation_warnings,
            }
            preserve_acceptance = (
                fallback
                and failure_kind == "no_fully_compliant_option"
                and previous_selection.get("fallback_accepted")
                and previous_selection.get("input_signature") == input_signature)
            if preserve_acceptance:
                selection_data.update({
                    "success": True,
                    "status": "fallback_accepted",
                    "fallback_accepted": True,
                    "engineering_compliant": False,
                    "layout_stale": False,
                })
                accepted_warning = (
                    "Fallback layout accepted by user despite failed screening "
                    "criteria; engineering review remains required.")
                selection_data["warnings"].append(accepted_warning)
            item["diffuser_selection"] = selection_data
            if (cad_room is not None and not fallback
                    and not saved_layout_errors):
                cad_room["diffusers"] = []
                cad_room["layout_stale"] = True
            elif cad_room is not None and fallback and not preserve_acceptance:
                cad_room["layout_stale"] = True
            self._mark_project_dirty()
            if fallback:
                self._update_vcd_branch_result(
                    item, fallback_selection.cfm_per_unit,
                    fallback_selection.pressure_drop_inwg)
                self.diff_model_name.setText(
                    f"{'Fallback Accepted' if preserve_acceptance else 'Fallback review'}: "
                    f"{layout.placed_quantity} × "
                    f"{fallback_selection.size_label} ({fallback_selection.model})")
                self.diff_metrics_lbl.setText(
                    ui_shell.format_fallback_status(selection_data))
                ui_shell.set_diffuser_rationale(
                    self.diff_rationale_lbl, fallback_selection.rationale)
                self.diff_apply_fallback_btn.setEnabled(
                    failure_kind == "no_fully_compliant_option"
                    and not preserve_acceptance)
                throw_t50_ft = fallback_selection.throw_t50_ft
                canvas_positions = fallback_positions_ft
                canvas_model = fallback_selection.model
            else:
                item.pop("vcd_selection", None)
                self.diff_vcd_result_lbl.clear()
                self.diff_model_name.setText("No feasible diffuser layout")
                self.diff_metrics_lbl.setText(
                    "<b>Placement failed:</b> " + "<br>".join(errors))
                ui_shell.set_diffuser_rationale(
                    self.diff_rationale_lbl,
                    {"summary": failure_kind.replace("_", " ").title()})
                throw_t50_ft = 0
                canvas_positions = []
                canvas_model = ""
            self._set_diffuser_canvas_data(
                max(w_ft, 1.0), max(l_ft, 1.0), canvas_positions,
                throw_t50_ft, canvas_model,
                cad_room=cad_room if geometry.is_valid else None,
                geometry=geometry if geometry.is_valid else None)
            detail = "; ".join(errors)
            self.status.setText(
                f"{'Review required' if fallback else 'Calculation failed'} "
                f"for {sys_name}: {detail or failure_kind or 'No valid layout'}.")
            self._render_diffusers_summary_table()
            return

        sel = layout.performance
        self._update_vcd_branch_result(
            item, sel.cfm_per_unit, sel.pressure_drop_inwg)
        room = room_layout_from_geometry(geometry)
        room_ach = ach(cfm, room)
        positions = layout.positions_ft
        from diffuser_calculator import diffuser_orientation_records
        orientation_records = diffuser_orientation_records(
            geometry, layout.positions_m, sel)
        orientation_warnings = [
            warning for record in orientation_records
            for warning in record.get("warnings", [])]
        adpi_pass = sel.adpi_ok
        adpi_val = sel.adpi_ratio
        adpi_val_min = sel.adpi_ratio_min
        adpi_lo, adpi_hi = ADPI_BANDS.get(sel.kind, (0.7, 1.2))
        delta_t_f = sel.delta_t_f
        delta_t_limit = sel.delta_t_limit_f
        if cad_room is not None:
            diffuser_positions = _cad_diffuser_records(
                cad_room, layout.positions_m, ft_to_m(sel.throw_t50_ft),
                orientation_records)
            cad_room["diffusers"] = diffuser_positions
            cad_room["layout_stale"] = False
            cad_room["layout_validation_errors"] = []

        item["diffuser_selection"] = {
            "success": True, "status": "valid",
            "fallback_available": False,
            "fallback_accepted": False,
            "engineering_compliant": True,
            "model": sel.model, "size": sel.size_label,
            "requested_quantity": layout.requested_quantity,
            "recommended_quantity": layout.recommended_quantity,
            "placed_quantity": layout.placed_quantity,
            "required_cfm": layout.required_cfm,
            "actual_total_cfm": layout.actual_total_cfm,
            "qty": layout.placed_quantity, "cfm_each": sel.cfm_per_unit,
            "v_fpm": sel.neck_velocity_fpm,
            "dp_inwg": sel.pressure_drop_inwg, "nc": sel.nc_estimated,
            "pressure_ok": sel.pressure_ok,
            "t50_ft": sel.throw_t50_ft, "t100_ft": sel.throw_t100_ft,
            "spacing_max_ft": sel.spacing_max_ft, "ach": room_ach,
            "adpi_pass": adpi_pass, "adpi_val": adpi_val,
            "adpi_val_min": adpi_val_min,
            "adpi_window": f"{adpi_lo}-{adpi_hi}",
            "delta_t_f": delta_t_f,
            "delta_t_limit_f": delta_t_limit,
            "rationale": dict(sel.rationale),
            "selected_option_index": selected_option_index,
            "selected_option_key": selected_option_key,
            "input_signature": input_signature,
            "positions": positions, "positions_m": layout.positions_m,
            "orientations": orientation_records,
            "orientation_warnings": orientation_warnings,
            "room_w_ft": w_ft, "room_l_ft": l_ft, "room_h_ft": h_ft,
            "app_key": app_key, "type_label": type_label,
            "max_nc": max_nc_val, "max_dp": max_dp,
            "warnings": list(layout.warnings), "errors": [],
            "geometry_signature": geometry_signature,
            "wall_clearance_ok": layout.wall_clearance_ok,
            "spacing_ok": layout.spacing_ok,
            "layout_stale": False,
            "is_cad": cad_room is not None,
        }
        self._mark_project_dirty()

        self.diff_model_name.setText(
            f"{sel.qty} × {sel.model} ({sel.size_label})"
            + (" [CAD]" if cad_room is not None else ""))
        ui_shell.set_diffuser_rationale(self.diff_rationale_lbl, sel.rationale)
        if delta_t_f is None:
            dt_html = "Unverified (sensible load unavailable)"
        else:
            dt_over = (
                delta_t_limit is not None and delta_t_f > delta_t_limit)
            dt_color = "#F59E0B" if dt_over else "#10B981"
            dt_html = (
                f"<span style='color:{dt_color};font-weight:700'>"
                f"{delta_t_f:.1f}°F</span>")
            if delta_t_limit is not None:
                dt_html += f" (Table 4 max {delta_t_limit:.0f}°F)"
        warn_html = ""
        if layout.warnings:
            items = "".join(f"<li>{w}</li>" for w in layout.warnings)
            warn_html = (
                "<div style='margin-top:8px;padding:8px 10px;"
                "border:1px solid #B45309;border-radius:6px;"
                "background:#3F2A14'>"
                "<b style='color:#FBBF24'>Engineering review</b>"
                f"<ul style='margin:6px 0 0 18px;color:#FDE68A'>"
                f"{items}</ul></div>"
            )
        acoustic_display = (
            f"NC {sel.nc_estimated:.0f} dB"
            if sel.nc_estimated is not None else sel.nc_label
        )
        self.diff_metrics_lbl.setText(
            f"<b>CFM / unit:</b> {sel.cfm_per_unit:,.0f} CFM &nbsp;|&nbsp; "
            f"<b>Neck Velocity:</b> {sel.neck_velocity_fpm:,.0f} FPM &nbsp;|&nbsp; "
            f"<b>ΔP:</b> {sel.pressure_drop_inwg:.4f} in.wg &nbsp;|&nbsp; "
            f"<b>Acoustic result:</b> {acoustic_display}<br>"
            f"<b>Legacy throw proxy range:</b> {sel.throw_t100_ft:.1f} – "
            f"{sel.throw_t50_ft:.1f} ft (terminal-velocity basis unverified) &nbsp;|&nbsp; "
            f"<b>ACH:</b> {room_ach:.1f} &nbsp;|&nbsp; "
            f"<b>ΔT:</b> {dt_html}<br>"
            f"<b>Air pattern:</b> "
            f"{ui_shell.diffuser_orientation_summary(orientation_records)}<br>"
            f"{ui_shell.format_t50_screening(adpi_pass, adpi_val_min, adpi_val, adpi_lo, adpi_hi)}"
            + warn_html)
        self._set_diffuser_canvas_data(
            max(w_ft, 1.0), max(l_ft, 1.0), positions,
            sel.throw_t50_ft, sel.model, cad_room=cad_room,
            geometry=geometry)
        self._render_diffusers_summary_table()
        self.status.setText(
            f"Diffuser layout calculated for {sys_name}: "
            f"{layout.placed_quantity} × {sel.size_label} ({sel.model})"
            + ("; engineering review required." if layout.warnings else "."))
        self._mark_project_dirty()

    def _on_return_cfm_changed(self, value):
        """Persist return airflow and invalidate any explicit P4 return network."""
        sys_name = self.diff_sys_combo.currentText()
        if sys_name in self.cart:
            self.cart[sys_name]["return_cfm"] = float(value)
            return_records = [
                record for record in (self._p4_state or {}).get("return_terminals", [])
                if isinstance(record, dict)
                and str(record.get("system_id") or "") == str(sys_name)
            ]
            return_update_error = None
            if return_records:
                from integration.p4_dependency_coordinator import (
                    invalidate_for_return_change,
                    update_p4_return_terminal_airflow,
                )

                if len(return_records) == 1:
                    target_grille_id = str(return_records[0].get("return_grille_id") or "")
                    try:
                        update_p4_return_terminal_airflow(
                            self._p4_state,
                            system_id=str(sys_name),
                            return_grille_id=target_grille_id,
                            airflow_cfm=float(value),
                        )
                    except (TypeError, ValueError) as exc:
                        return_update_error = str(exc)
                    else:
                        return_records = [
                            record for record in self._p4_state["return_terminals"]
                            if str(record.get("system_id") or "") == str(sys_name)
                        ]

                context = self._equipment_context()
                for record in return_records:
                    network_id = str(record.get("network_id") or "").strip()
                    invalidate_for_return_change(
                        context,
                        self._p4_state,
                        room_id=str(record.get("project_room_id") or ""),
                        network_ids=(network_id,) if network_id else (),
                        reason=(
                            f"Return airflow changed for system {sys_name}; "
                            "the saved return network requires recalculation."
                        ),
                        source_value={
                            "system_id": str(sys_name),
                            "return_airflow_cfm": float(value),
                            "return_grille_id": record.get("return_grille_id"),
                        },
                    )
                self.duct_design_page.set_project_network_state(self._p4_state, self.project_relationships)
            self._mark_project_dirty()
            p4_allocations = [
                record for record in (self._p4_state or {}).get("airflow_allocations", [])
                if isinstance(record, dict)
                and str(record.get("system_id") or "") == str(sys_name)
            ]
            if p4_allocations:
                if return_update_error:
                    self.status.setText(
                        f"P4 return airflow update blocked: {return_update_error}. "
                        "Affected return-network results were marked STALE."
                    )
                elif len(return_records) == 1:
                    self.status.setText(
                        "Explicit return airflow was updated for the single mapped P4 return "
                        "terminal and its typed DuctNetwork input. The network is now STALE and "
                        "must be recalculated; supply diffuser selection was not recalculated."
                    )
                elif len(return_records) > 1:
                    self.status.setText(
                        "This system has multiple P4 return terminals. The system-level return "
                        "airflow was not split between rooms; each room's return airflow needs "
                        "an explicit allocation before recalculation."
                    )
                else:
                    self.status.setText(
                        "Return airflow changed, but this P4 system has no explicit return "
                        "terminal records. No return network or pressure result can be verified."
                    )
                return
        self._calculate_current_diffuser()

    def _apply_diffuser_fallback(self):
        """Validate, then atomically accept the current review candidate."""
        sys_name = self.diff_sys_combo.currentText()
        item = self.cart.get(sys_name)
        reason = None
        if not item:
            reason = "No current system is selected."
        selection = (item or {}).get("diffuser_selection") or {}
        if reason is None and self._diffuser_calculation_pending:
            reason = "Diffuser calculation is still in progress."
        if reason is None and selection.get("status") != "no_fully_compliant_option":
            reason = "The latest result is not an acceptable fallback candidate."
        if reason is None and not selection.get("fallback_available"):
            reason = "No fallback layout is available."
        if reason is None and selection.get("fallback_accepted"):
            reason = "This fallback layout has already been accepted."

        positions = selection.get("positions")
        positions_m = selection.get("positions_m")
        if reason is None and (not isinstance(positions, (list, tuple))
                               or not isinstance(positions_m, (list, tuple))
                               or not positions or len(positions) != len(positions_m)):
            reason = "Fallback coordinates are missing or their quantities do not match."
        if reason is None and selection.get("qty") not in (None, len(positions)):
            reason = "Fallback quantity does not match the proposed coordinates."

        def finite_points(value, label):
            try:
                points = [(float(point[0]), float(point[1])) for point in value]
            except (IndexError, KeyError, TypeError, ValueError):
                return None, f"Fallback {label} contain malformed coordinates."
            if any(not math.isfinite(x) or not math.isfinite(y) for x, y in points):
                return None, f"Fallback {label} contain non-finite coordinates."
            return points, None

        points_ft = points_meters = None
        if reason is None:
            points_ft, reason = finite_points(positions, "feet")
        if reason is None:
            points_meters, reason = finite_points(positions_m, "meters")

        cad_room = item.get("cad_room_data") if item else None
        geometry = None
        if reason is None:
            from room_geometry import RoomGeometry
            try:
                if cad_room is not None:
                    geometry = RoomGeometry.from_dict(cad_room)
                else:
                    from diffuser_calculator import ft_to_m
                    width = float(selection.get("room_w_ft"))
                    length = float(selection.get("room_l_ft"))
                    height = float(selection.get("room_h_ft"))
                    geometry = RoomGeometry.from_vertices(
                        [(0, 0), (ft_to_m(width), 0),
                         (ft_to_m(width), ft_to_m(length)), (0, ft_to_m(length))],
                        ft_to_m(height))
            except (KeyError, TypeError, ValueError, IndexError):
                geometry = None
            if geometry is None or not geometry.is_valid:
                reason = "Current room geometry is invalid and must be corrected."

        if reason is None:
            from airflow_utils import design_airflow_cfm
            from diffuser_calculator import (
                selection_signature_from_stored, selection_signatures_match)
            sensible = float(item.get("sensible_btu") or 0)
            expected_signature = selection_signature_from_stored(
                selection,
                total_cfm=design_airflow_cfm(item),
                sensible_load_btuh=sensible if sensible > 0 else None,
                geometry_signature={
                    "vertices": [list(point) for point in geometry.vertices],
                    "height_m": geometry.height_m},
                type_label=selection.get("type_label", ""),
                application=selection.get("app_key", "office_priv"),
                max_nc=(float(selection.get("max_nc") or 0) or None),
                max_dp_inwg=float(selection.get("max_dp", 0.20) or 0.20))
            if not selection_signatures_match(
                    selection.get("input_signature"), expected_signature):
                reason = "Fallback inputs are stale; recalculate before accepting."

        if reason is None:
            from diffuser_calculator import diffuser_face_half_extent_m, get_catalog
            from placement_engine import validate_diffuser_layout
            try:
                candidate = next(
                    option for option in get_catalog(selection.get("type_label", ""))
                    if option.model == selection.get("model")
                    and option.size_label == selection.get("size"))
                face_extent = diffuser_face_half_extent_m(candidate)
            except (StopIteration, ValueError, TypeError):
                reason = "The fallback diffuser model is no longer in the catalog."
            if reason is None:
                validation = validate_diffuser_layout(
                    geometry, points_meters, face_half_extent_m=face_extent)
                if not validation.valid:
                    reason = f"Fallback placement is unsafe: {validation.reason}"

        if reason is not None:
            self.diff_apply_fallback_btn.setEnabled(False)
            self.status.setText(f"Fallback not accepted: {reason}")
            self.status.setStyleSheet("color: #f87171;")
            return False

        # No mutable project state is changed until every check above passes.
        selection["success"] = True
        selection["status"] = "fallback_accepted"
        selection["fallback_accepted"] = True
        selection["engineering_compliant"] = False
        selection["layout_stale"] = False
        selection["warnings"] = list(selection.get("warnings", []))
        acceptance_warning = (
            "Fallback layout accepted by user despite failed screening criteria; "
            "engineering review remains required.")
        if acceptance_warning not in selection["warnings"]:
            selection["warnings"].append(acceptance_warning)

        if cad_room is not None:
            cad_room["diffusers"] = _cad_diffuser_records(
                cad_room, points_meters,
                float(selection.get("t50_ft", 0) or 0) * 0.3048,
                selection.get("orientations"))
            cad_room["layout_stale"] = False
            self.diff_canvas.cad_room = cad_room
        self._mark_project_dirty()
        self.diff_model_name.setText(
            f"Fallback Accepted: {selection['qty']} × "
            f"{selection['size']} ({selection['model']})")
        self.diff_metrics_lbl.setText(ui_shell.format_fallback_status(selection))
        self._set_diffuser_canvas_data(
            max(float(selection.get("room_w_ft", 1) or 1), 1),
            max(float(selection.get("room_l_ft", 1) or 1), 1), points_ft,
            float(selection.get("t50_ft", 0) or 0), selection.get("model", ""),
            cad_room=cad_room)
        ui_shell.set_diffuser_rationale(
            self.diff_rationale_lbl, selection.get("rationale", {}))
        self.diff_apply_fallback_btn.setEnabled(False)
        self._render_diffusers_summary_table()
        self._refresh_shell()
        self.status.setText(
            f"Fallback diffuser layout accepted for {sys_name}; engineering "
            "review is still required.")
        self.status.setStyleSheet("color: #fbbf24;")
        return True

    def _auto_select_all_diffusers(self):
        """Queue all cart systems and solve them sequentially off the GUI thread."""
        if not self.cart:
            QMessageBox.information(
                self, "Empty Cart", "No systems in the cart to process."
            )
            return

        self._diffuser_auto_queue = list(self.cart.keys())
        self._diffuser_auto_failures = []
        self._diffuser_auto_active = True
        self.diff_auto_btn.setEnabled(False)
        self._auto_select_next_diffuser()

    def _auto_select_next_diffuser(self):
        if not getattr(self, "_diffuser_auto_active", False):
            return
        if not self._diffuser_auto_queue:
            self._diffuser_auto_active = False
            self.diff_auto_btn.setEnabled(True)
            self._on_diffuser_sys_changed(recalculate=False)
            failures = self._diffuser_auto_failures
            if failures:
                QMessageBox.warning(
                    self, "Diffuser selection completed with failures",
                    "Review these failures:\n\n" + "\n".join(failures))
            else:
                QMessageBox.information(
                    self, "Completed", "Optimized diffuser selection completed for all systems.")
            return
        sys_name = self._diffuser_auto_queue.pop(0)
        self.diff_sys_combo.blockSignals(True)
        self.diff_sys_combo.setCurrentText(sys_name)
        self.diff_sys_combo.blockSignals(False)
        self.diff_progress.setText(
            f"{len(self.cart) - len(self._diffuser_auto_queue)}/{len(self.cart)} calculating")
        self._calculate_current_diffuser()

    def open_room_registry(self):
        """Review canonical room records and explicit HAP source mappings."""
        from integration.room_registry_dialog import RoomRegistryDialog

        before = self.project_room_service.to_dict()
        dialog = RoomRegistryDialog(
            self, self.project_room_service, self._p3_phase2_rooms(),
            project_key=(str(Path(self._project_path).resolve())
                         if self._project_path else None),
            source_identity=((self._hap_import_lifecycle.get("current") or {})
                             .get("source_identity")),
            source_revision=((self._hap_import_lifecycle.get("current") or {})
                             .get("import_revision")),
        )
        dialog.exec()
        if self.project_room_service.to_dict() != before:
            self._mark_project_dirty()
            self._p3_refresh_systems()
            self._p3_load_requirement()
            self._render_project_rooms()

    def _render_project_rooms(self):
        """Render session-only CAD rooms without changing diffuser state."""
        table = getattr(self, "cad_rooms_table", None)
        combo = getattr(self, "diff_sys_combo", None)
        if table is None or combo is None:
            return
        system_id = str(combo.currentText() or "").strip()
        rooms = self.project_room_service.list_rooms(system_id) if system_id else ()
        table.setRowCount(len(rooms))
        for row, room in enumerate(rooms):
            values = (
                room.name,
                f"{room.area_m2:.2f}",
                f"{room.perimeter_m:.2f}",
                f"{room.ceiling_height_m:.2f}" if room.ceiling_height_m is not None else "Not specified",
                "Valid" if room.validation_status == "valid" else room.validation_status,
                "Yes" if room.interior_holes_m else "No",
                "No" if not room.downstream_placement_supported else "Yes",
            )
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(value))
        table.resizeRowsToContents()
        label = getattr(self, "cad_rooms_status", None)
        if label is not None:
            label.setText(
                f"{len(rooms)} accepted CAD room(s) for system {system_id}. "
                "Saved in the project room registry; no diffuser calculation was triggered."
                if rooms else "No CAD rooms accepted for this system in the current session."
            )

    def open_cad_workspace_for_current_system(self):
        """Capture CAD rooms for the active diffuser system only."""
        system_id = str(self.diff_sys_combo.currentText() or "").strip()
        if not system_id or system_id not in self.cart:
            QMessageBox.information(
                self, "No System Selected",
                "Select a valid active system from the Diffuser Selection page first.")
            return
        dialog = CADWorkspaceDialog(self)
        if dialog.exec() != QDialog.Accepted or dialog.workspace_result is None:
            return
        self._synchronize_cad_workspace(dialog.workspace_result, system_id)

    def _synchronize_cad_workspace(self, workspace_result, system_id):
        """Apply only user-confirmed CAD source-to-canonical room mappings."""
        from hashlib import sha256
        from uuid import uuid4

        from duct_design.cad.io import import_dxf
        from integration.cad_relationship_adapters import CadDrawingIdentity
        from integration.cad_room_synchronization import (
            CadRoomMapping, CadRoomSynchronization, synchronize_cad_rooms,
        )

        source_path = Path(workspace_result.source_drawing)
        try:
            source_bytes = source_path.read_bytes()
            cad_import = import_dxf(source_path, target_units="meters")
            digest = sha256(source_bytes).hexdigest()
            if sha256(source_path.read_bytes()).hexdigest() != digest:
                raise ValueError("The CAD source changed while it was being imported.")
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            QMessageBox.warning(
                self, "CAD synchronization unavailable",
                f"The source DXF could not be verified; no room changes were applied.\n\n{exc}",
            )
            return
        drawing_id, ok = QInputDialog.getText(
            self, "Identify CAD drawing",
            "Enter a stable drawing ID used for this source drawing:",
        )
        drawing_id = drawing_id.strip()
        if not ok or not drawing_id:
            return

        existing_sessions = {
            str(cad.get("source_session"))
            for room in self.project_room_service.list_all_rooms()
            for cad in [
                (self.project_room_service.relationship(room.project_room_id)
                 .get("source_mappings") or {}).get("cad") or {}
            ]
            if cad.get("source_drawing") == drawing_id and cad.get("source_session")
        }
        if len(existing_sessions) > 1:
            QMessageBox.warning(
                self, "Ambiguous CAD drawing identity",
                "This drawing ID has multiple recorded CAD sessions. No synchronization was applied.",
            )
            return
        session_id = next(iter(existing_sessions), uuid4().hex)
        revision = f"sha256:{digest}"
        identity = CadDrawingIdentity(
            drawing_id=drawing_id, session_id=session_id,
            revision=revision, import_fingerprint=digest,
        )

        candidates = tuple(workspace_result.accepted_candidates)
        if not candidates:
            QMessageBox.information(
                self, "No CAD rooms",
                "The CAD workspace contains no accepted room candidates.",
            )
            return

        mappings = []
        room_options = ["Create new canonical ProjectRoom"] + [
            f"{room.name} | {room.project_room_id}"
            for room in self.project_room_service.list_rooms(system_id)
        ]
        rooms_by_label = {
            f"{room.name} | {room.project_room_id}": room
            for room in self.project_room_service.list_rooms(system_id)
        }
        for candidate in candidates:
            source_room_id, ok = QInputDialog.getText(
                self, "Identify CAD room",
                f"Stable source room ID for {candidate.name!r} "
                "(leave blank to keep this candidate unmapped):",
            )
            if not ok:
                return
            source_room_id = source_room_id.strip()
            if not source_room_id:
                continue
            handles_text, ok = QInputDialog.getText(
                self, "Verify CAD source entities",
                "Comma-separated source entity handles verified in the drawing "
                "(leave blank if unavailable):",
            )
            if not ok:
                return
            handles = tuple(
                value.strip() for value in handles_text.split(",") if value.strip()
            )
            selected, ok = QInputDialog.getItem(
                self, "Select canonical room",
                f"Explicitly map CAD room {source_room_id!r} to a canonical room:",
                room_options, 0, False,
            )
            if not ok:
                return
            canonical = rooms_by_label.get(selected)
            project_room_id = canonical.project_room_id if canonical else uuid4().hex
            mappings.append(CadRoomMapping(
                source_room_id=source_room_id,
                project_room_id=project_room_id,
                name=candidate.name,
                exterior_polygon_m=candidate.exterior_polygon_m,
                interior_holes_m=candidate.interior_holes_m,
                source_entity_handles=handles,
                source_identifiers={
                    "capture_candidate_id": str(candidate.candidate_id),
                },
                source_layers=candidate.source_layers,
                ceiling_height_m=candidate.ceiling_height_m,
                metadata={
                    **dict(candidate.metadata),
                    "resolved_units": workspace_result.resolved_units,
                },
            ))

        if not mappings:
            QMessageBox.information(
                self, "No CAD mappings",
                "No source room was explicitly mapped. The canonical registry is unchanged.",
            )
            return
        reason, ok = QInputDialog.getText(
            self, "CAD mapping audit reason",
            "Enter the reason for confirming these CAD room mappings:",
        )
        reason = reason.strip()
        if not ok or not reason:
            return
        confirmed = QMessageBox.question(
            self, "Confirm CAD room mappings",
            f"Apply {len(mappings)} explicit CAD-to-canonical room mapping(s)? "
            "Unmapped source rooms will not be linked.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if confirmed != QMessageBox.Yes:
            return

        try:
            synchronization = synchronize_cad_rooms(
                CadRoomSynchronization(
                    identity=identity, cad_import=cad_import,
                    system_id=system_id, mappings=tuple(mappings),
                    project_key=self.project_room_service.project_key,
                ),
                self.project_room_service,
                actor="Reviewer", reason=reason,
            )
        except (KeyError, OSError, TypeError, ValueError) as exc:
            QMessageBox.warning(
                self, "CAD rooms not synchronized",
                f"No room changes were applied.\n\n{exc}",
            )
            return

        self._remember_cad_drawing_source(source_path, identity, cad_import)
        rooms = [
            self.project_room_service.get(system_id, room_id)
            for room_id in synchronization.synchronized_room_ids
        ]
        self._invalidate_project_dependency(
            "geometry", "CAD source geometry changed.",
            source_value=[{
                "project_room_id": room.project_room_id,
                "geometry_revision": room.geometry_revision,
                "exterior_polygon_m": room.exterior_polygon_m,
                "interior_holes_m": room.interior_holes_m,
            } for room in rooms if room is not None],
        )
        self._mark_project_dirty()
        self._render_project_rooms()
        skipped = len(candidates) - len(mappings)
        self.status.setText(
            f"Synchronized {len(synchronization.synchronized_room_ids)} explicitly mapped "
            f"CAD room(s) for {system_id}; {skipped} candidate(s) remain unmapped. "
            "No diffuser calculation was triggered."
        )

    def open_room_designer_for_current_system(self):
        """Open the Room Designer with bidirectional project synchronization."""
        sys_name = self.diff_sys_combo.currentText()
        if not sys_name or sys_name not in self.cart:
            QMessageBox.information(
                self, "No System Selected",
                "Please select a system from the cart first.")
            return

        item = self.cart[sys_name]
        canonical_room = None
        if self.project_room_service.has_rooms:
            canonical_rooms = self.project_room_service.list_rooms(sys_name)
            if not canonical_rooms:
                QMessageBox.warning(
                    self, "No canonical room for system",
                    "This project has a unified room registry, but no canonical room is associated with the selected system.")
                return
            labels = [f"{room.name} | {room.room_id}" for room in canonical_rooms]
            current_id = item.get("canonical_room_id")
            current = next((i for i, room in enumerate(canonical_rooms)
                            if room.room_id == current_id), 0)
            selected, ok = QInputDialog.getItem(
                self, "Associate Room Designer",
                "Select the canonical room explicitly; names are not used to infer a link:",
                labels, current, False)
            if not ok:
                return
            canonical_room = canonical_rooms[labels.index(selected)]
            if canonical_room.interior_holes_m:
                QMessageBox.warning(
                    self, "Unsupported Designer geometry",
                    "Room Designer cannot preserve interior holes in this workflow. No calculation was started.")
                return

        from airflow_utils import design_airflow_cfm
        cfm = design_airflow_cfm(item)
        if canonical_room is not None:
            try:
                self.project_room_service.require_ready_for_calculation(
                    canonical_room.room_id, expected_system_id=sys_name,
                    expected_project_key=(
                        str(Path(self._project_path).resolve())
                        if self._project_path else None))
            except (KeyError, TypeError, ValueError) as exc:
                cfm = 0.0
                self.status.setText(
                    f"Room Designer is in layout-only mode until approval is current: {exc}")
        existing_room = item.get("cad_room_data")
        if canonical_room is not None and not (
                existing_room
                and existing_room.get("canonical_room_id") == canonical_room.room_id
                and existing_room.get("geometry_revision") == canonical_room.geometry_revision):
            vertices = canonical_room.exterior_polygon_m
            walls = []
            for index, start in enumerate(vertices):
                end = vertices[(index + 1) % len(vertices)]
                walls.append({
                    "length": math.dist(start, end),
                    "angle": math.degrees(math.atan2(
                        end[1] - start[1], end[0] - start[0])) % 360.0,
                })
            existing_room = {
                "name": canonical_room.name,
                "canonical_room_id": canonical_room.room_id,
                "geometry_revision": canonical_room.geometry_revision,
                "height": canonical_room.ceiling_height_m or 2.8,
                "wall_thickness": 0.20,
                "origin": list(vertices[0]),
                "walls": walls, "openings": [], "diffusers": [],
                "returns": [], "layout_stale": False,
            }
        selection = item.get("diffuser_selection") or {}

        try:
            from diffuser_calculator import (
                ft_to_m,
                get_catalog,
                m_to_ft,
                option_key,
                rank_options,
                select_return_diffusers,
            )
            from room_designer import RoomDesignerDialog
        except (ImportError, SyntaxError) as e:
            QMessageBox.critical(self, "Import Error",
                                 f"Cannot import room_designer: {e}")
            return

        # Build a rectangular room from the input dimensions if no design exists.
        if not existing_room:
            w_m = round(ft_to_m(self.diff_width.value()), 2)
            l_m = round(ft_to_m(self.diff_length.value()), 2)
            h_m = round(ft_to_m(self.diff_height.value()), 2)
            walls = [
                {"length": w_m, "angle": 0.0},
                {"length": l_m, "angle": 90.0},
                {"length": w_m, "angle": 180.0},
                {"length": l_m, "angle": 270.0},
            ]
            ds = item.get("diffuser_selection") or {}
            pos = ds.get("positions", [])
            t50_m = ft_to_m(float(ds.get("t50_ft", 8.0) or 8.0))
            existing_room = {
                "name": sys_name,
                "height": h_m,
                "wall_thickness": 0.20,
                "walls": walls,
                "openings": [],
                "diffusers": [
                    {"tag": f"D{i+1}",
                     "x_m": ft_to_m(px), "y_m": ft_to_m(py),
                     "throw_t50_m": t50_m}
                    for i, (px, py) in enumerate(pos)
                ],
            }

        app_key = selection.get("app_key", "office_priv")
        type_label = selection.get("type_label", "Circular")
        max_nc = selection.get("max_nc") or None
        max_dp_value = selection.get("max_dp", 0.20)
        max_dp = float(0.20 if max_dp_value is None else max_dp_value)
        sensible_load = float(item.get("sensible_btu", 0) or 0)
        sensible_load_btuh = sensible_load if sensible_load > 0 else None

        selected_option_key = selection.get("selected_option_key")
        saved_option_index = selection.get("selected_option_index")
        try:
            selected_option_index = (
                int(saved_option_index)
                if saved_option_index is not None
                and not isinstance(saved_option_index, bool) else -1
            )
        except (TypeError, ValueError, OverflowError):
            selected_option_index = -1

        def recommended_diffuser_count(room_layout):
            """Spec for the candidate chosen on the Diffuser page.

            The Room Designer must screen throw, T50/L and 3-way patterns with
            the same model, quantity and airflow per outlet as the page; using
            the global best-ranked option here made it report wall-throw
            warnings for a different diffuser than the one selected.
            """
            if cfm <= 0:
                return None
            options = rank_options(
                cfm, application=app_key, catalog=get_catalog(type_label),
                max_nc=max_nc, max_dp_inwg=max_dp, room=room_layout,
                sensible_load_btuh=sensible_load_btuh, top=24)
            if not options:
                return None
            if selected_option_key:
                selected_candidate = next(
                    (option for option in options
                     if option_key(option) == selected_option_key),
                    None,
                )
                if selected_candidate is None:
                    # A saved key is an identity contract. Never silently
                    # substitute a newly ranked candidate when it disappears.
                    return None
                return selected_candidate
            if not 0 <= selected_option_index < len(options):
                return None
            return options[selected_option_index]

        return_cfm = float(self.diff_return_cfm.value() or 0.0)

        def recommended_returns(room_layout):
            if return_cfm <= 0:
                return None
            return select_return_diffusers(
                return_cfm, application=app_key, max_nc=max_nc,
                max_dp=max_dp, ceiling_height_ft=room_layout.room_h_ft,
                floor_area_ft2=room_layout.floor_area_ft2)

        dlg = RoomDesignerDialog(
            parent=self, room_data=existing_room,
            system_cfm=cfm, system_name=sys_name,
            n_target_provider=recommended_diffuser_count,
            return_spec_provider=recommended_returns)

        if dlg.exec():
            res = dlg.get_result_data()
            if res.get("apply_blockers"):
                QMessageBox.warning(
                    self, "Room layout is not ready",
                    "The Room Designer did not pass its save gates:\n"
                    + "\n".join(str(reason) for reason in res["apply_blockers"])
                )
                return
            geometry_changed = False
            previous_room_data = item.get("cad_room_data") or {}
            if canonical_room is not None:
                from room_geometry import RoomGeometry
                try:
                    designer_geometry = RoomGeometry.from_dict(res["room_dict"])
                    prior_vertices = canonical_room.exterior_polygon_m
                    same_geometry = (
                        len(designer_geometry.vertices) == len(prior_vertices)
                        and all(math.dist(a, b) <= 1e-8
                                for a, b in zip(
                                    designer_geometry.vertices, prior_vertices,
                                    strict=True))
                        and math.isclose(
                            designer_geometry.height_m,
                            canonical_room.ceiling_height_m or designer_geometry.height_m,
                            rel_tol=0, abs_tol=1e-8))
                    updated_room = canonical_room
                    if not same_geometry:
                        updated_room = self.project_room_service.update_geometry(
                            sys_name, canonical_room.room_id,
                            designer_geometry.vertices)
                        geometry_changed = True
                        self._invalidate_project_dependency(
                            "geometry", "Canonical room geometry changed.",
                            source_value={
                                "project_room_id": canonical_room.room_id,
                                "geometry_revision": updated_room.geometry_revision,
                                "exterior_polygon_m": updated_room.exterior_polygon_m,
                                "interior_holes_m": updated_room.interior_holes_m,
                            },
                        )
                    reason, ok = QInputDialog.getText(
                        self, "Confirm Designer association",
                        "Reason for associating this Designer layout with the selected canonical room:")
                    if not ok or not reason.strip():
                        return
                    designer_id = str(item.get("designer_room_id") or uuid.uuid4().hex)
                    item["designer_room_id"] = designer_id
                    self.project_room_service.confirm_source_mapping(
                        canonical_room.room_id, "designer", designer_id,
                        source_name=canonical_room.name, source_system_id=sys_name,
                        actor="Reviewer", reason=reason.strip(),
                        confidence=1.0, reasons=("explicit_user_selection",))
                    res["room_dict"]["canonical_room_id"] = canonical_room.room_id
                    res["room_dict"]["geometry_revision"] = updated_room.geometry_revision
                    if not same_geometry:
                        res["layout_stale"] = True
                        res["layout_validation_errors"] = list(dict.fromkeys(
                            list(res.get("layout_validation_errors", [])) + [
                                f"Canonical room geometry changed to revision {updated_room.geometry_revision}; diffuser layout requires review."]))
                    for diffuser in res["room_dict"].get("diffusers", []):
                        diffuser["canonical_room_id"] = canonical_room.room_id
                        if same_geometry:
                            diffuser["geometry_revision"] = updated_room.geometry_revision
                        else:
                            diffuser["stale"] = True
                            diffuser["stale_reason"] = (
                                f"Canonical room geometry changed to revision "
                                f"{updated_room.geometry_revision}.")
                    for return_placement in res["room_dict"].get("returns", []):
                        return_placement["canonical_room_id"] = canonical_room.room_id
                        if same_geometry:
                            return_placement["geometry_revision"] = updated_room.geometry_revision
                        else:
                            return_placement["stale"] = True
                            return_placement["stale_reason"] = (
                                f"Canonical room geometry changed to revision "
                                f"{updated_room.geometry_revision}.")
                    for indoor_unit in res["room_dict"].get("indoor_units", []):
                        indoor_unit["canonical_room_id"] = canonical_room.room_id
                        indoor_unit["geometry_revision"] = updated_room.geometry_revision
                    item["canonical_room_id"] = canonical_room.room_id
                except (KeyError, TypeError, ValueError) as exc:
                    QMessageBox.warning(
                        self, "Room association not saved", str(exc))
                    return
            item["cad_room_data"] = res["room_dict"]
            item["cad_room_data"]["layout_stale"] = bool(res["layout_stale"])
            item["cad_room_data"]["layout_validation_errors"] = list(
                res.get("layout_validation_errors", []))
            placement_reviewed = (
                canonical_room is not None
                and not geometry_changed
                and not item["cad_room_data"]["layout_stale"]
                and not item["cad_room_data"]["layout_validation_errors"]
            )
            previous_indoor = {
                row.get("indoor_unit_id"): row
                for row in previous_room_data.get("indoor_units", [])
                if isinstance(row, dict)
            }
            for collection_name in ("diffusers", "returns", "indoor_units"):
                for placement in item["cad_room_data"].get(collection_name, []):
                    if not isinstance(placement, dict):
                        continue
                    placement["placement_verified"] = placement_reviewed
                    if collection_name != "indoor_units":
                        continue
                    old = previous_indoor.get(placement.get("indoor_unit_id"))
                    position_changed = old is None or any(
                        old.get(axis) != placement.get(axis) for axis in ("x_m", "y_m")
                    )
                    placement["placement_verified"] = (
                        placement_reviewed
                        and (
                            old is None
                            or old.get("placement_verified") is True
                            or position_changed
                        )
                    )
                    rotation_changed = (
                        old is not None
                        and old.get("rotation_deg") != placement.get("rotation_deg")
                    )
                    placement["rotation_verified"] = (
                        placement.get("rotation_verified") is True
                        or (placement_reviewed and rotation_changed)
                    )
            def _placement_records_signature(records):
                # Verification/staleness flags are derived review metadata, not
                # physical placement inputs. Compare stable placement payloads only.
                return [
                    {
                        key: value for key, value in record.items()
                        if key not in {
                            "placement_verified", "rotation_verified",
                            "stale", "stale_reason",
                        }
                    }
                    for record in records
                    if isinstance(record, dict)
                ]

            indoor_unit_placement_changed = (
                _placement_records_signature(
                    previous_room_data.get("indoor_units", []))
                != _placement_records_signature(
                    item["cad_room_data"].get("indoor_units", []))
            )
            placement_changed = any(
                previous_room_data.get(key, []) != item["cad_room_data"].get(key, [])
                for key in ("diffusers", "returns")
            )
            if (placement_changed or indoor_unit_placement_changed) and not geometry_changed:
                placement_value = {
                    "system_id": str(sys_name),
                    "canonical_room_id": (
                        canonical_room.room_id if canonical_room is not None else None),
                    "diffusers": item["cad_room_data"].get("diffusers", []),
                    "returns": item["cad_room_data"].get("returns", []),
                    "indoor_units": item["cad_room_data"].get("indoor_units", []),
                }
                if indoor_unit_placement_changed:
                    reason = "Indoor Unit placement changed."
                    if canonical_room is not None:
                        from integration.p4_dependency_coordinator import (
                            invalidate_for_indoor_unit_placement_change,
                        )
                        context = self._equipment_context()
                        invalidate_for_indoor_unit_placement_change(
                            context,
                            self._p4_state,
                            room_id=canonical_room.room_id,
                            reason=reason,
                            source_value=placement_value,
                        )
                        self._unified_dependencies = context.unified_dependencies
                        self.duct_design_page.set_project_network_state(
                            self._p4_state, self.project_relationships)
                    else:
                        # Keep the legacy no-registry path compatible while still
                        # invalidating the project-level equipment dependants.
                        self._invalidate_project_dependency(
                            "equipment", reason, source_value=placement_value)
                else:
                    reason = "Diffuser or return placement changed."
                    self._invalidate_project_dependency(
                        "diffuser", reason, source_value=placement_value)
                    if canonical_room is not None:
                        current = self.project_room_service.dependency_state(
                            canonical_room.room_id)["diffuser"]
                        revision = int(current["revision"]) + 1
                        self.project_room_service.record_dependency(
                            canonical_room.room_id, "diffuser", revision=revision,
                            input_value=placement_value, result_value=placement_value)
                        self.project_room_service.invalidate_dependencies(
                            canonical_room.room_id, source="diffuser",
                            source_revision=revision, reason=reason,
                            source_status=("INVALID" if item["cad_room_data"][
                                "layout_stale"] else None))
                    if item["cad_room_data"]["layout_stale"]:
                        self._unified_dependencies["diffuser"]["status"] = "INVALID"
                        self._unified_dependencies["diffuser"]["reason"] = (
                            "Saved placement is stale or failed validation.")
            self._mark_project_dirty()
            item["floor_area_ft2"] = res["area_sqft"]

            room_w_ft = res["room_w_ft"]
            room_l_ft = res["room_l_ft"]
            self.diff_width.blockSignals(True)
            self.diff_length.blockSignals(True)
            self.diff_height.blockSignals(True)
            self.diff_width.setValue(round(room_w_ft, 1))
            self.diff_length.setValue(round(room_l_ft, 1))
            self.diff_height.setValue(round(res["height_ft"], 1))
            self.diff_width.blockSignals(False)
            self.diff_length.blockSignals(False)
            self.diff_height.blockSignals(False)

            self.diff_canvas.cad_room = res["room_dict"]

            diff_list = res.get("diffusers") or res["room_dict"].get("diffusers", [])
            return_list = res.get("returns") or res["room_dict"].get("returns", [])
            expected_return = item.get("return_diffuser_selection") or {}
            from room_designer import return_placement_status
            return_status = return_placement_status(
                expected_return.get("quantity"), len(return_list))
            expected_return.update({
                "placement_status": return_status["status"],
                "placed_quantity": return_status["placed_quantity"],
                "placement_warning": return_status["warning"],
            })
            item["return_diffuser_selection"] = expected_return
            layout_validation_errors = list(
                res.get("layout_validation_errors", []))
            if diff_list and not res["layout_stale"]:
                positions_ft = [(m_to_ft(d["x_m"]), m_to_ft(d["y_m"]))
                                for d in diff_list]
                self.diff_canvas.positions = positions_ft
                ds = item.setdefault("diffuser_selection", {})
                ds["positions"] = positions_ft
                ds["positions_m"] = [
                    (d["x_m"], d["y_m"]) for d in diff_list]
                ds["qty"] = len(positions_ft)
                ds["cfm_each"] = cfm / max(1, len(positions_ft))
                ds["layout_stale"] = False
            elif layout_validation_errors:
                positions_ft = []
                for diffuser in diff_list:
                    try:
                        x_m = float(diffuser["x_m"])
                        y_m = float(diffuser["y_m"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if math.isfinite(x_m) and math.isfinite(y_m):
                        positions_ft.append((m_to_ft(x_m), m_to_ft(y_m)))
                self.diff_canvas.positions = positions_ft
                ds = item.setdefault("diffuser_selection", {})
                ds["positions"] = positions_ft
                ds["positions_m"] = [
                    (d["x_m"], d["y_m"]) for d in diff_list]
                ds["qty"] = len(positions_ft)
                ds["cfm_each"] = cfm / max(1, len(positions_ft))
                ds["layout_stale"] = True
                ds["success"] = False
                ds["status"] = "invalid_saved_layout"
                ds["errors"] = layout_validation_errors
            else:
                self.diff_canvas.positions = []
                ds = item.setdefault("diffuser_selection", {})
                ds["positions"] = []
                ds["positions_m"] = []
                ds["layout_stale"] = True

            ds["orientations"] = [
                {
                    "tag": str(diffuser.get("tag") or f"D{i + 1}"),
                    "pattern": diffuser.get("pattern", ""),
                    "model": diffuser.get("model", ""),
                    "blank_side_deg": diffuser.get("blank_side_deg"),
                    "wall_ratios": dict(diffuser.get("wall_ratios", {})),
                    "warnings": list(diffuser.get("warnings", [])),
                }
                for i, diffuser in enumerate(diff_list or [])
            ]

            if layout_validation_errors:
                self.status.setText(
                    f"⚠ CAD Room applied to {sys_name}, but its saved diffuser "
                    f"layout needs review: {'; '.join(layout_validation_errors)}")
                self.status.setStyleSheet("color: #fbbf24;")
                self._refresh_shell()
                return
            if return_status["status"] == "review":
                self.diff_return_result_lbl.setText(
                    self.diff_return_result_lbl.text()
                    + "<br><b style='color:#FBBF24'>Review:</b> "
                    + return_status["warning"])
                self.status.setText(
                    f"⚠ CAD Room applied to {sys_name}; "
                    f"{return_status['warning']}")
                self.status.setStyleSheet("color: #fbbf24;")
            else:
                self.status.setText(
                    f"📐 CAD Room applied to {sys_name}: "
                    f"{res['area_m2']:.2f} m² ({res['area_sqft']:,.0f} ft²)")
                self.status.setStyleSheet("color: #34d399;")
            self._calculate_current_diffuser()
            self._refresh_shell()

    def _render_diffusers_summary_table(self):
        """Renders the overview table for all systems."""
        headers = [
            "System",
            "Model",
            "Pattern / Blanked Side",
            "Size",
            "Qty",
            "CFM/ea",
            "V (fpm)",
            "\u0394P (in.wg)",
            "Acoustic result",
            "Legacy throw proxy (ft)",
            "ACH",
            "ΔT (°F)",
            "Legacy proxy/L screen (not ADPI)",
            "Status",
        ]
        self.diff_summary_table.setColumnCount(len(headers))
        self.diff_summary_table.setHorizontalHeaderLabels(headers)
        self.diff_summary_table.setRowCount(len(self.cart))

        for r, (name, it) in enumerate(self.cart.items()):
            ds = it.get("diffuser_selection")
            vals = ui_shell.diffuser_summary_values(name, ds)
            for c, val in enumerate(vals):
                cell = QTableWidgetItem(val)
                cell.setTextAlignment(Qt.AlignCenter)
                self.diff_summary_table.setItem(r, c, cell)
        self.diff_summary_table.resizeColumnsToContents()

    def _prepare_schedule_dxf_rows(self):
        """Prepare complete consulting-grade schedule for AutoCAD DXF (Equipment + Diffusers)."""
        from airflow_utils import airflow_summary_text
        headers = [
            "TAG",
            "CATALOG",
            "SYSTEM MODEL",
            "INDOOR UNIT",
            "OUTDOOR UNIT",
            "COOL MBH",
            "SENS MBH",
            "REQUIRED CFM",
            "AVAILABLE UNIT CFM",
            "DESIGN CFM",
            "AIRFLOW POINT ESP (in.wg)",
            "AIRFLOW STATUS / PROVENANCE",
            "REQUIRED ESP in.wg",
            "REQUIRED ESP SOURCE / STATUS",
            "AVAILABLE ESP in.wg",
            "HEAT MBH",
            "EER",
            "POWER SUPPLY",
            "MCA (A)",
            "MOP (A)",
            "LIQ. (in)",
            "GAS (in)",
            "WEIGHT (kg)",
            "SOUND dBA",
        ]
        rows = []
        for item in self.cart.values():
            pref = item.get("table_prefix", "")
            spec = report_builder.get_site_specs(self.conn, DB, pref, item["model"])

            cool_mbh = f"{(float(item.get('rated_capacity', 0) or 0) / 1000.0):.1f}"
            sens_val = item.get("sensible_btu", 0)
            sens_mbh = f"{(float(sens_val) / 1000.0):.1f}" if sens_val else "---"
            heat_val = item.get("heating_btu", 0)
            heat_mbh = f"{(float(heat_val) / 1000.0):.1f}" if heat_val else "---"

            mca_str = f"{spec.get('mca'):.1f}" if spec.get("mca") is not None else "---"
            mop_str = f"{spec.get('mop'):.0f}" if spec.get("mop") is not None else "---"
            wt_str = f"{spec.get('weight', 0):.0f}" if spec.get("weight") else "---"

            rows.append(
                [
                    str(item["system"]),
                    str(item["catalog"]),
                    str(item["model"]),
                    str(item.get("indoor_model", "") or "---"),
                    str(item.get("outdoor_model", "") or "---"),
                    cool_mbh,
                    sens_mbh,
                    f"{float(item.get('required_cfm', item.get('cfm', 0)) or 0):.0f}",
                    (f"{float(item['available_unit_cfm']):.0f}"
                     if item.get("available_unit_cfm") is not None
                     else "Unknown / unverified"),
                    f"{float(item.get('design_cfm', item.get('cfm', 0)) or 0):.0f}",
                    (f"{float(item['airflow_esp_inwg']):.3f}"
                     if item.get("airflow_esp_inwg") is not None else "Unknown"),
                    airflow_summary_text(item),
                    (f"{float(item.get('required_esp_inwg', item.get('requested_esp_inwg'))):.2f}"
                     if item.get('required_esp_inwg', item.get('requested_esp_inwg')) is not None
                     and float(item.get('required_esp_inwg', item.get('requested_esp_inwg'))) > 0
                     else "Unknown / unverified"),
                    (
                        str(
                            (item.get("required_esp_provenance") or {}).get(
                                "source_reference"
                            )
                            or "Source not captured"
                        )
                        + " ["
                        + str(
                            (item.get("required_esp_provenance") or {}).get(
                                "status", "SOURCE_NOT_CAPTURED"
                            )
                        )
                        + "]"
                    ),
                    (f"{float(item['esp']):.2f}"
                     if item.get("esp") is not None and float(item["esp"]) > 0
                     else "Unknown"),
                    heat_mbh,
                    f"{float(item.get('eer', 0) or 0):.2f}"
                    if item.get("eer")
                    else "---",
                    str(item.get("power_supply", "") or "---"),
                    mca_str,
                    mop_str,
                    spec.get("liquid", "---"),
                    spec.get("gas", "---"),
                    wt_str,
                    f"{float(item.get('sound_dba', 0) or 0):.1f}"
                    if item.get("sound_dba")
                    else "---",
                ]
            )

        # Prepare Diffuser Schedule Table for CAD
        diff_headers = [
            "TAG",
            "ROOM AREA",
            "DIFFUSER MODEL",
            "SIZE",
            "QTY",
            "CFM / EA",
            "NECK VEL (FPM)",
            "dP (in.wg)",
            "ACOUSTIC RESULT",
            "LEGACY THROW PROXY (ft)",
            "ACH",
            "LEGACY THROW PROXY/L SCREENING (ADPI NOT VERIFIED)",
            "ΔT (°F)",
            "TABLE 4 MAX ΔT (°F)",
            "STATUS / WARNINGS",
            "SELECTION RATIONALE",
        ]
        diff_rows = []
        from diffuser_report import _solve_system_diffuser
        for item in self.cart.values():
            ds = _solve_system_diffuser(item)
            area_str = (
                f"{item.get('floor_area_ft2', 0):.1f} SQ.FT"
                if item.get("floor_area_ft2") else "---")
            is_valid = "error" not in ds
            warnings = ds.get("warnings", [])
            if ds.get("error"):
                warnings = [ds["error"]]
            rationale = ds.get("rationale", {}).get("summary", "")
            diff_rows.append(
                [
                    str(item["system"]),
                    area_str,
                    str(ds.get("model", "---")),
                    str(ds.get("size", "---")),
                    str(ds.get("qty", "---")),
                    f"{ds.get('cfm_each', 0):,.0f}" if is_valid else "---",
                    f"{ds.get('v_fpm', 0):,.0f}" if is_valid else "---",
                    f"{ds.get('dp_inwg', 0):.4f}" if is_valid else "---",
                    (f"NC {ds['nc']:.0f}" if ds.get("nc") is not None
                     else str(ds.get("nc_label") or "Not published")) if is_valid else "---",
                    f"{ds.get('t50_ft', 0):.1f}" if is_valid else "---",
                    f"{ds.get('ach', 0):.1f}" if is_valid else "---",
                    ("Within screening band" if ds.get("adpi_ok") else
                     "Review screening estimate") if is_valid else "Unverified",
                    (f"{ds['delta_t_f']:.1f}" if ds.get("delta_t_f") is not None
                     else "Unverified"),
                    (f"{ds['delta_t_limit_f']:.1f}"
                     if ds.get("delta_t_limit_f") is not None else "---"),
                    "; ".join(warnings),
                    str(rationale),
                ])

        secondary_tables = []
        if diff_rows:
            secondary_tables.append(
                {
                    "title": "AIR OUTLET & DIFFUSER SCHEDULE (AL-ANDALOSIA)",
                    "headers": diff_headers,
                    "rows": diff_rows,
                }
            )

        return headers, rows, secondary_tables

    def export_cad_schedule(self):
        """Export the selection cart directly to an AutoCAD DXF Schedule table."""
        if not self.cart:
            QMessageBox.warning(
                self,
                "Empty Cart",
                "Add at least one model to the Selection Cart first.",
            )
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export AutoCAD Schedule",
            "hvac_equipment_schedule.dxf",
            "AutoCAD DXF Files (*.dxf)",
        )
        if not path:
            return
        try:
            headers, rows, sec_tables = self._prepare_schedule_dxf_rows()
            from exporters import export_dxf

            export_dxf(
                path,
                headers,
                rows,
                title="DUCT DX EQUIPMENT SCHEDULE",
                secondary_tables=sec_tables,
            )
        except (OSError, ValueError, TypeError, IndexError,
                RuntimeError, ImportError) as exc:
            logging.getLogger(__name__).exception("CAD schedule export failed")
            QMessageBox.critical(
                self, "CAD Export Failed",
                f"Could not generate the AutoCAD schedule:\n{exc}")
            return
        self.status.setText(f"✅ AutoCAD Schedule exported → {path}")
        self.status.setStyleSheet("color: #34d399;")
        QMessageBox.information(
            self,
            "AutoCAD Export Successful",
            f"Equipment Schedule successfully generated for AutoCAD:\n{path}\n\n"
            "You can open or INSERT this DXF file directly in AutoCAD / CAD.",
        )

    def export_unified_project_cad(self):
        """Export verified project geometry without replacing existing CAD exports."""
        if self._project_cad_export_in_progress:
            return
        self._project_cad_export_in_progress = True
        if hasattr(self, "project_export_btn"):
            self.project_export_btn.setEnabled(False)
        try:
            path, _ = QFileDialog.getSaveFileName(
                self,
                "Unified Project CAD Export",
                "unified_hvac_project.dxf",
                "AutoCAD DXF Files (*.dxf)",
            )
            if not path:
                return
            destination = Path(path)
            overwrite = False
            if destination.exists():
                answer = QMessageBox.question(
                    self,
                    "Confirm DXF Overwrite",
                    f"The file already exists:\n{destination}\n\nReplace it?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    return
                overwrite = True

            from integration.project_cad_export import ProjectCadExportRequest
            from integration.project_cad_export_sources import (
                build_project_cad_export_sources,
            )
            from integration.project_cad_export_service import ProjectCadExportService

            request = ProjectCadExportRequest(
                destination_path=destination,
                overwrite=overwrite,
            )
            cad_project_data = self.cad_page.to_project_data()
            sources = build_project_cad_export_sources(
                cad_source_path=cad_project_data.get("source_path"),
                cad_target_units=self.cad_page.unit_combo.currentData(),
                project_room_service=self.project_room_service,
                project_relationships=self.project_relationships,
                cart=self.cart,
            )
            service = ProjectCadExportService()
            self.status.setText("Preparing unified project CAD snapshot…")
            QApplication.processEvents()
            workflow = service.prepare(
                request,
                project_room_service=self.project_room_service,
                project_relationships=self.project_relationships,
                confirmed_selections=self._confirmed_selections,
                cart=self.cart,
                project_components=self.project_components,
                p4_state=self._p4_state,
                unified_dependencies=self._unified_dependencies,
                project_name=Path(self._project_path).stem if self._project_path else None,
                cad_drawings=sources.cad_drawings,
                verified_placements=sources.verified_placements,
                source_diagnostics=sources.unavailable,
            )
            readiness = workflow.readiness
            unavailable = readiness.unavailable_objects
            details = [
                f"Snapshot: {'built' if readiness.snapshot_built else 'unavailable'}",
                f"Structural validation: {'valid' if readiness.structurally_valid else 'blocked'}",
                f"Verified DXF geometry: {len(readiness.exportable_objects)} object(s)",
                f"Unavailable geometry/objects: {len(unavailable)}",
                (
                    "Spatial coverage: full"
                    if readiness.full_spatial_coverage
                    else "Spatial coverage: partial or unavailable"
                ),
            ]
            for item in unavailable[:8]:
                details.append(
                    f"- {item.entity_type} {item.entity_id or '(identity unavailable)'}: "
                    f"{item.reason}"
                )
            if sources.unavailable:
                details.extend(["", "Source evidence unavailable:"])
                details.extend(f"- {reason}" for reason in sources.unavailable[:8])
            warning_messages = [
                finding.message
                for finding in readiness.findings
                if finding.severity.value in {"WARNING", "ERROR"}
            ]
            if warning_messages:
                details.extend(["", "Validation findings:"])
                details.extend(f"- {message}" for message in warning_messages[:8])
            report = "\n".join(details)
            if not readiness.dxf_export_possible:
                QMessageBox.warning(
                    self,
                    "Unified Project Export Not Ready",
                    "No DXF was written. Verified export geometry is unavailable or "
                    "validation errors remain.\n\n" + report,
                )
                self.status.setText("Unified project CAD export is not ready.")
                return
            if readiness.state.value == "ready_with_warnings":
                answer = QMessageBox.question(
                    self,
                    "Export Verified Geometry Only",
                    "The export contains only verified geometry. Unavailable geometry "
                    "will not be invented or included.\n\n" + report
                    + "\n\nContinue with this partial export?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                if answer != QMessageBox.Yes:
                    self.status.setText("Unified project CAD export cancelled.")
                    return
            self.status.setText("Writing verified unified project CAD geometry…")
            QApplication.processEvents()
            result = service.export(workflow)
            self.status.setText(f"Unified project CAD exported → {result.dxf.path}")
            self.status.setStyleSheet("color: #34d399;")
            QMessageBox.information(
                self,
                "Unified Project CAD Export Complete",
                f"DXF written to:\n{result.dxf.path}\n\n"
                f"Generated entities: {len(result.dxf.entities)}\n"
                f"Unavailable items: {len(result.geometry.unavailable)}\n\n"
                "P4 topology is not represented as a duct route unless verified spatial "
                "CAD geometry was available.",
            )
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            logging.getLogger(__name__).exception("Unified project CAD export failed")
            QMessageBox.critical(
                self,
                "Unified Project CAD Export Failed",
                f"No successful export was reported.\n\n{exc}",
            )
            self.status.setText("Unified project CAD export failed.")
            self.status.setStyleSheet("color: #f87171;")
        finally:
            self._project_cad_export_in_progress = False
            if hasattr(self, "project_export_btn"):
                self.project_export_btn.setEnabled(True)


def main() -> int:
    """Launch the desktop application."""
    configure_application_logging()
    logging.getLogger(__name__).info("Duct DX desktop application starting")
    app = QApplication(sys.argv)
    win = App()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
