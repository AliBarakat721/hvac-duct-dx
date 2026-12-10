"""Theme-aware SVG icons for the Duct DX Qt UI."""
from __future__ import annotations
import base64, html, re
from functools import lru_cache
from importlib.resources import files
from PySide6.QtCore import QByteArray,QBuffer,QIODevice,QSize,Qt
from PySide6.QtGui import QIcon,QPainter,QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication,QHBoxLayout,QLabel,QWidget
ROLES={"default":("#e5e7eb","#93c5fd","#6b7280"),"accent":("#60a5fa","#93c5fd","#6b7280"),"on_primary":("#ffffff","#ffffff","#6b7280"),"muted":("#9ca3af","#e5e7eb","#4b5563")}
STATUS_COLORS={"info":"#60a5fa","success":"#34d399","warning":"#fbbf24","error":"#f87171"}
SIZES=(16,20,24,32,48)
_NAME=re.compile(r"^[a-z][a-z0-9_]*$")
def _app():
    if QApplication.instance() is None: raise RuntimeError("Create QApplication before rendering HVAC icons.")
@lru_cache(maxsize=128)
def _source(name):
    if not isinstance(name,str) or not _NAME.fullmatch(name): raise ValueError(f"Invalid icon name: {name!r}")
    path=files("hvac_icons").joinpath("assets",name+".svg")
    if not path.is_file(): raise FileNotFoundError(f"Unknown HVAC icon: {name}")
    source=path.read_text(encoding="utf-8")
    if "currentColor" not in source: raise ValueError(f"Icon {name!r} has no currentColor.")
    return source
@lru_cache(maxsize=512)
def _pixmap(name,color,size):
    _app()
    if size<=0: raise ValueError("Icon size must be positive.")
    renderer=QSvgRenderer(QByteArray(_source(name).replace("currentColor",color).encode()))
    if not renderer.isValid(): raise ValueError(f"Invalid SVG for {name!r}.")
    image=QPixmap(size,size); image.fill(Qt.transparent)
    painter=QPainter(image); renderer.render(painter); painter.end()
    return image
@lru_cache(maxsize=256)
def icon(name,role="default"):
    if role not in ROLES: raise ValueError(f"Unknown icon role: {role!r}")
    normal,active,disabled=ROLES[role]; result=QIcon()
    for size in SIZES:
        result.addPixmap(_pixmap(name,normal,size),QIcon.Normal,QIcon.Off)
        result.addPixmap(_pixmap(name,active,size),QIcon.Active,QIcon.Off)
        result.addPixmap(_pixmap(name,active,size),QIcon.Selected,QIcon.Off)
        result.addPixmap(_pixmap(name,disabled,size),QIcon.Disabled,QIcon.Off)
    return result
def status_icon(kind):
    if kind not in STATUS_COLORS: raise ValueError(f"Unknown status icon: {kind!r}")
    result=QIcon()
    for size in SIZES: result.addPixmap(_pixmap(kind,STATUS_COLORS[kind],size))
    return result
def pixmap(name,size=20,color="#e5e7eb"): return _pixmap(name,color,size)
def icon_label(name,text,role="accent",size=22,style="font-size:18px;font-weight:bold;color:#60a5fa;"):
    if role not in ROLES: raise ValueError(f"Unknown icon role: {role!r}")
    box=QWidget(); layout=QHBoxLayout(box); layout.setContentsMargins(0,0,0,0); layout.setSpacing(8)
    image=QLabel(box); image.setPixmap(_pixmap(name,ROLES[role][0],size))
    label=QLabel(text,box); label.setStyleSheet(style); layout.addWidget(image); layout.addWidget(label)
    return box
def set_status_label(label,kind,message,size=16):
    if kind not in STATUS_COLORS: raise ValueError(f"Unknown status icon: {kind!r}")
    buf=QBuffer(); buf.open(QIODevice.WriteOnly)
    if not _pixmap(kind,STATUS_COLORS[kind],size).save(buf,"PNG"):
        buf.close(); raise RuntimeError(f"Could not render {kind!r} icon.")
    data=base64.b64encode(bytes(buf.data())).decode("ascii"); buf.close()
    label.setTextFormat(Qt.RichText)
    label.setText(f'<img src="data:image/png;base64,{data}" width="{size}" height="{size}"> <span style="color:{STATUS_COLORS[kind]}">{html.escape(str(message))}</span>')
def set_button(button,name,role="on_primary",size=18):
    button.setIcon(icon(name,role)); button.setIconSize(QSize(size,size))
