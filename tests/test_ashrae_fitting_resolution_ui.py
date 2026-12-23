from __future__ import annotations

import os
from dataclasses import replace
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication

from duct_design.cad.qt_page import CadIntegrationPage
from duct_design.fitting.ashrae_database.auto_resolver import (
    reviewed_rectangular_90_elbow_rule,
    resolve_fitting_schedule,
)
from duct_design.fitting.ashrae_database.repository import AshraeFittingDatabase
from duct_design.routing.ashrae_resolution_dialog import AshraeFittingResolutionDialog
from duct_design.routing.cad_package import build_routed_cad_package
from duct_design.routing.project_adapter import ProjectRoutingResult, RoutedNetwork
from duct_design.routing.spatial_router import RoutedSegment
from integration.project_cad_export import (
    DuctNetworkExportSnapshot, DuctNodeSnapshot, DuctSegmentSnapshot,
)


def _network():
    return DuctNetworkExportSnapshot(
        network_id="SUP-UI",
        network_type="SUPPLY",
        source_node_id="SRC",
        nodes=(
            DuctNodeSnapshot("SRC", "SOURCE"),
            DuctNodeSnapshot("J", "JUNCTION"),
            DuctNodeSnapshot("T1", "TERMINAL"),
            DuctNodeSnapshot("T2", "TERMINAL"),
        ),
        segments=(
            DuctSegmentSnapshot("MAIN", "SRC", "J", 10.0, 900.0, 18.0, 10.0),
            DuctSegmentSnapshot("B1", "J", "T1", 8.0, 400.0, 12.0, 8.0),
            DuctSegmentSnapshot("B2", "J", "T2", 8.0, 500.0, 14.0, 8.0),
        ),
    )


def _package():
    routed = ProjectRoutingResult((
        RoutedNetwork("SUP-UI", "SUPPLY", (
            RoutedSegment("MAIN", ((0.0, 5.0), (4.0, 5.0)), 4.0, 0, 18.0 * 0.0254),
            RoutedSegment("B1", ((4.0, 5.0), (4.0, 0.0), (10.0, 0.0)), 11.0, 1, 12.0 * 0.0254),
            RoutedSegment("B2", ((4.0, 5.0), (4.0, 10.0), (10.0, 10.0)), 11.0, 1, 14.0 * 0.0254),
        ), ()),
    ))
    return build_routed_cad_package(routed, (_network(),))


def test_ashrae_dialog_resolves_reviewed_elbows_and_explains_unsupported_tee():
    app = QApplication.instance() or QApplication([])
    package = _package()
    dialog = AshraeFittingResolutionDialog(package, (_network(),))
    assert dialog.table.columnCount() == 11
    dialog._density_edits["SUP-UI"].setText("1.2")
    dialog.radius_confirmation.setChecked(True)
    for fitting in package.fitting_schedule:
        if fitting.fitting_type == "ELBOW_90_RECTANGULAR":
            combo = dialog._construction_combos[fitting.fitting_id]
            combo.setCurrentIndex(combo.findData("SMOOTH_RADIUS_NO_VANES"))
            dialog._radius_edits[fitting.fitting_id].setText("18")
    assert dialog.resolve()
    resolved = {item.fitting_id: item for item in dialog.package.fitting_resolutions}
    elbows = [item for item in package.fitting_schedule if item.fitting_type == "ELBOW_90_RECTANGULAR"]
    tees = [item for item in package.fitting_schedule if item.fitting_type == "RECTANGULAR_TEE"]
    assert len(elbows) == 2
    assert all(
        resolved[item.fitting_id].status == "RESOLVED_PROVISIONAL"
        for item in elbows
    ), [resolved[item.fitting_id].message for item in elbows]
    assert len(tees) == 1
    assert resolved[tees[0].fitting_id].status == "INSUFFICIENT_DATA"
    assert "main-path and branch-path" in resolved[tees[0].fitting_id].message
    assert dialog.use_button.isEnabled()
    dialog.close()
    app.processEvents()


def test_ashrae_dialog_keeps_other_fitting_results_when_one_radius_is_missing():
    app = QApplication.instance() or QApplication([])
    package = _package()
    dialog = AshraeFittingResolutionDialog(package, (_network(),))
    dialog._density_edits["SUP-UI"].setText("1.2")
    dialog.radius_confirmation.setChecked(True)
    elbows = [item for item in package.fitting_schedule if item.fitting_type == "ELBOW_90_RECTANGULAR"]
    for fitting in elbows:
        combo = dialog._construction_combos[fitting.fitting_id]
        combo.setCurrentIndex(combo.findData("SMOOTH_RADIUS_NO_VANES"))
    dialog._radius_edits[elbows[0].fitting_id].setText("18")
    assert dialog.resolve()
    results = {item.fitting_id: item for item in dialog.package.fitting_resolutions}
    assert results[elbows[0].fitting_id].status == "RESOLVED_PROVISIONAL", results[elbows[0].fitting_id].message
    assert results[elbows[1].fitting_id].status == "INSUFFICIENT_DATA"
    assert "explicit numeric input" in results[elbows[1].fitting_id].message
    dialog.close()
    app.processEvents()


def test_ashrae_dialog_resolves_mitered_elbow_with_cr3_6():
    app = QApplication.instance() or QApplication([])
    package = _package()
    dialog = AshraeFittingResolutionDialog(package, (_network(),))
    dialog._density_edits["SUP-UI"].setText("1.2")
    dialog.radius_confirmation.setChecked(True)
    elbows = [
        item for item in package.fitting_schedule
        if item.fitting_type == "ELBOW_90_RECTANGULAR"
    ]
    assert len(elbows) == 2
    assert all(item.angle_deg == 90.0 for item in elbows)
    assert all(item.construction_type is None for item in elbows)
    mitered_combo = dialog._construction_combos[elbows[0].fitting_id]
    mitered_combo.setCurrentIndex(mitered_combo.findData("MITERED_NO_VANES"))
    smooth_combo = dialog._construction_combos[elbows[1].fitting_id]
    smooth_combo.setCurrentIndex(smooth_combo.findData("SMOOTH_RADIUS_NO_VANES"))
    dialog._radius_edits[elbows[1].fitting_id].setText("18")
    assert dialog.resolve()
    results = {item.fitting_id: item for item in dialog.package.fitting_resolutions}
    mitered = results[elbows[0].fitting_id]
    assert mitered.status == "RESOLVED_PROVISIONAL", mitered.message
    assert mitered.ashrae_key == "CR3-6"
    assert mitered.fitting_input.geometry.construction_type == "MITERED_NO_VANES"
    assert mitered.fitting_input.geometry.radius_in is None
    artifact_dir = os.environ.get("DUCT_DX_GUI_ARTIFACT_DIR")
    if artifact_dir:
        Path(artifact_dir).mkdir(parents=True, exist_ok=True)
        dialog.show()
        app.processEvents()
        screenshot = Path(artifact_dir) / "ashrae-mitered-elbow-resolution-dialog.png"
        assert dialog.grab().save(str(screenshot))
    dialog.close()
    app.processEvents()


def test_p4_apply_action_requires_complete_resolved_schedule_and_emits_package():
    app = QApplication.instance() or QApplication([])
    network = DuctNetworkExportSnapshot(
        network_id="SUP-ELBOW",
        network_type="SUPPLY",
        source_node_id="SRC",
        nodes=(DuctNodeSnapshot("SRC", "SOURCE"), DuctNodeSnapshot("TERM", "TERMINAL")),
        segments=(DuctSegmentSnapshot("S1", "SRC", "TERM", 10.0, 1500.0, 12.0, 12.0),),
    )
    routed = ProjectRoutingResult((
        RoutedNetwork("SUP-ELBOW", "SUPPLY", (
            RoutedSegment("S1", ((0.0, 0.0), (2.0, 0.0), (2.0, 3.0)), 5.0, 1, 12.0 * 0.0254),
        ), ()),
    ))
    package = build_routed_cad_package(routed, (network,))
    assert len(package.fitting_schedule) == 1
    assert package.fitting_schedule[0].fitting_type == "ELBOW_90_RECTANGULAR"

    page = CadIntegrationPage()
    page._p6_package = package
    page._populate_p6_apply_networks()
    assert not page.p6_apply_fittings_button.isEnabled()

    reviewed_schedule = (
        replace(
            package.fitting_schedule[0],
            construction_type="SMOOTH_RADIUS_NO_VANES",
            angle_deg=90.0,
        ),
    )
    with AshraeFittingDatabase() as database:
        resolutions = resolve_fitting_schedule(
            reviewed_schedule,
            (network,),
            database,
            {reviewed_schedule[0].fitting_id: reviewed_rectangular_90_elbow_rule(radius_in=18.0)},
            air_density_kg_m3=1.2,
        )
    resolved_package = replace(
        package,
        fitting_schedule=reviewed_schedule,
        fitting_resolutions=resolutions,
    )
    page._p6_package = resolved_package
    page._populate_p6_apply_networks()
    assert not page.p6_apply_fittings_button.isEnabled()
    page._p6_p4_ready_network_ids = {"SUP-ELBOW"}
    page._populate_p6_apply_networks()
    assert page.p6_apply_fittings_button.isEnabled()

    emitted = []
    page.p6_fitting_package_apply_requested.connect(
        lambda network_id, routed_package: emitted.append((network_id, routed_package))
    )
    assert page.apply_p6_fittings_to_p4()
    assert emitted == [("SUP-ELBOW", resolved_package)]
    page.p6_ashrae_button.setEnabled(True)
    page.invalidate_spatial_routes()
    assert page._p6_package is None
    assert not page.p6_ashrae_button.isEnabled()
    assert not page.p6_apply_fittings_button.isEnabled()
    assert not page._p6_p4_ready_network_ids
    page.close()
    app.processEvents()
