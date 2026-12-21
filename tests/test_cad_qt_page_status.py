from duct_design.cad.qt_page import CadIntegrationPage


class _LabelStub:
    def __init__(self):
        self.text = ""
        self.style = ""

    def setText(self, value):
        self.text = value

    def setStyleSheet(self, value):
        self.style = value


class _PageStub:
    def __init__(self):
        self.p4_status = _LabelStub()


def test_p4_integration_status_distinguishes_pending_success_and_failure():
    page = _PageStub()

    CadIntegrationPage.set_p4_integration_status(
        page, None, "P4 integration pending"
    )
    assert page.p4_status.text == "P4 integration pending"
    assert "warning" not in page.p4_status.style.lower()
    assert "#fbbf24" in page.p4_status.style

    CadIntegrationPage.set_p4_integration_status(
        page, True, "P4 integration complete"
    )
    assert page.p4_status.text == "P4 integration complete"
    assert "#34d399" in page.p4_status.style

    CadIntegrationPage.set_p4_integration_status(
        page, False, "P4 integration blocked"
    )
    assert page.p4_status.text == "P4 integration blocked"
    assert "#f87171" in page.p4_status.style
