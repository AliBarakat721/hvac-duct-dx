"""Advanced object-snap (OSNAP) tests.

Covers the four snap modes at the geometry level (endpoint, intersection,
nearest, midpoint), the priority resolver, screen-pixel tolerance and the
live yellow marker in the real :class:`main.CadView`.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import math

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import geometry_engine as ge
import CADViewer_Enhanced_Final.main as app_main
from core import Drawing, Layer, Polyline
