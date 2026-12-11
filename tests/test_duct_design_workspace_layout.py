import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_duct_design_workspaces_are_separated_and_scope_is_explicit(qapp):
    from duct_design.qt_page import DuctDesignTab

    page = DuctDesignTab()
    try:
        assert page.workspace_tabs.count() == 2
        assert page.workspace_tabs.tabText(0) == "Connected Network (Manual)"
        assert page.workspace_tabs.tabText(1) == "Independent Sizing"
        assert page.findChild(type(page.load_cart_network_button), "loadCartNetworkButton") is None
        assert page.load_cart_network_button.text() == "Preview Selection Cart"
        assert page.calculate_network_button.text() == "Calculate Manual Network"
        assert "review-only preview" in page.network_workspace.findChildren(
            __import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel
        )[0].text()
        assert "Independent sizing only" in page.sizing_workspace.findChildren(
            __import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel
        )[0].text()
    finally:
        page.close()
