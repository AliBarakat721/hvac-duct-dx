"""Regression tests for accepting checked CAD room-detection candidates."""
import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QTableWidgetItem

from CADViewer_Enhanced_Final.core import Room
from CADViewer_Enhanced_Final.main import DetectPreviewDialog


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _dialog(qapp):
    rooms = [
        Room(points=[(0, 0), (5, 0), (5, 4), (0, 4)], name="Room A"),
        Room(points=[(6, 0), (10, 0), (10, 4), (6, 4)], name="Room B"),
    ]
    return DetectPreviewDialog(rooms, {"method": "regression-test"})


def test_accept_selected_button_accepts_checked_rooms(qapp):
    dialog = _dialog(qapp)
    try:
        dialog.table.item(1, 0).setCheckState(Qt.Unchecked)
        qapp.processEvents()

        assert dialog.accept_btn.isEnabled()
        QTest.mouseClick(dialog.accept_btn, Qt.LeftButton)
        qapp.processEvents()

        assert dialog.result() == QDialog.Accepted
        assert [room.name for room in dialog.accepted_rooms()] == ["Room A"]
    finally:
        dialog.close()


def test_accept_selected_is_disabled_when_all_candidates_are_unchecked(qapp):
    dialog = _dialog(qapp)
    try:
        for row in range(dialog.table.rowCount()):
            dialog.table.item(row, 0).setCheckState(Qt.Unchecked)
        qapp.processEvents()

        assert not dialog.accept_btn.isEnabled()
        assert dialog.result() == QDialog.Rejected
    finally:
        dialog.close()


def test_accept_selected_reenables_after_candidate_is_checked_again(qapp):
    dialog = _dialog(qapp)
    try:
        for row in range(dialog.table.rowCount()):
            dialog.table.item(row, 0).setCheckState(Qt.Unchecked)
        qapp.processEvents()
        assert not dialog.accept_btn.isEnabled()

        dialog.table.item(0, 0).setCheckState(Qt.Checked)
        qapp.processEvents()
        assert dialog.accept_btn.isEnabled()
    finally:
        dialog.close()
