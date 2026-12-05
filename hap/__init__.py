"""Structured HAP report import primitives.

Parser-heavy exports are loaded lazily so unit normalization and other core
consumers do not require optional report-extraction dependencies at import time.
"""
from .models import (
    AirSystem,
    CoolingData,
    FanData,
    HAPParseResult,
    HAPProject,
    HAPSection,
    HeatingData,
    LoadData,
    Space,
    SourceValue,
    ValidationIssue,
    ValidationResult,
    VentilationData,
    Zone,
)

_LAZY_EXPORTS = {
    "FileDetector": ("hap.file_detector", "FileDetector"),
    "UnsupportedReportError": ("hap.file_detector", "UnsupportedReportError"),
    "to_legacy_system": ("hap.legacy_adapter", "to_legacy_system"),
    "SectionSplitter": ("hap.section_splitter", "SectionSplitter"),
    "StructuredHAPParser": ("hap.structured_parser", "StructuredHAPParser"),
    "validate_system": ("hap.validation", "validate_system"),
}


def __getattr__(name: str):
    if name in _LAZY_EXPORTS:
        import importlib
        module_name, attribute = _LAZY_EXPORTS[name]
        value = getattr(importlib.import_module(module_name), attribute)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "AirSystem", "CoolingData", "FanData", "FileDetector", "HAPParseResult",
    "HAPProject", "HAPSection", "HeatingData", "LoadData", "SectionSplitter", "Space", "SourceValue",
    "StructuredHAPParser", "UnsupportedReportError", "ValidationIssue",
    "ValidationResult", "VentilationData", "Zone", "to_legacy_system", "validate_system",
]
