import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import pytest
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication,QLabel,QPushButton,QTabWidget
from hvac_icons import icons
@pytest.fixture(scope="session")
def app():
    instance=QApplication.instance() or QApplication([])
    yield instance
def test_all_30_svg_assets_render(app):
    from importlib.resources import files
    names=[p.name[:-4] for p in files("hvac_icons").joinpath("assets").iterdir() if p.name.endswith(".svg")]
    assert len(names)==30
    for name in names:
        image=icons.pixmap(name,24)
        assert not image.isNull() and image.width()==24
def test_icon_states(app):
    item=icons.icon("fan")
    assert not item.isNull() and not item.pixmap(24,24).isNull()
    assert not item.pixmap(24,24,QIcon.Disabled).isNull()
def test_invalid_icon_and_role(app):
    with pytest.raises(FileNotFoundError): icons.icon("unknown_icon")
    with pytest.raises(ValueError): icons.icon("../fan")
    with pytest.raises(ValueError): icons.icon("fan","bad-role")
def test_widget_helpers(app):
    header=icons.icon_label("airflow","ESP Calculator")
    button=QPushButton("Calculate"); icons.set_button(button,"calculate")
    assert header.findChild(QLabel).pixmap() is not None and not button.icon().isNull()
def test_status_text_is_escaped(app):
    label=QLabel(); icons.set_status_label(label,"warning","<script>unsafe</script>")
    assert "&lt;script&gt;" in label.text() and "<script>" not in label.text()

def test_real_esp_dialog_uses_svg_icons(app):
    from main import ESPDialog
    dialog=ESPDialog(initial_cfm=500)
    try:
        tabs=dialog.findChild(QTabWidget)
        assert tabs is not None
        assert [tabs.tabText(i) for i in range(tabs.count())]==["Presets","Detailed Calculation"]
        assert all(not tabs.tabIcon(i).isNull() for i in range(tabs.count()))
        buttons={button.text():button for button in dialog.findChildren(QPushButton)}
        for name in ("Calculate","Apply","Cancel"):
            assert name in buttons
            assert not buttons[name].icon().isNull()
        assert dialog.findChild(QLabel, "missing") is None
        assert any(label.text()=="External Static Pressure Calculator" for label in dialog.findChildren(QLabel))
    finally:
        dialog.close()
