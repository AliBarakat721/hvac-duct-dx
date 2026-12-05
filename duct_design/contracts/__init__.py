"""Versioned Qt-independent contracts between room engineering and duct design."""
from .adapter import adapt_room_engineering_result
from .models import (
    CONTRACT_VERSION,
    DiagnosticSeverity,
    DuctDesignDiagnostic,
    DuctDesignOptions,
    DuctDesignProject,
    DuctDesignResult,
    DuctDesignRoomInput,
    DuctDesignValue,
    DuctTerminalInput,
    ValueSource,
)
from .validation import status_for_diagnostics, validate_project

__all__ = [
    "CONTRACT_VERSION",
    "DiagnosticSeverity",
    "DuctDesignDiagnostic",
    "DuctDesignOptions",
    "DuctDesignProject",
    "DuctDesignResult",
    "DuctDesignRoomInput",
    "DuctDesignValue",
    "DuctTerminalInput",
    "ValueSource",
    "adapt_room_engineering_result",
    "status_for_diagnostics",
    "validate_project",
]
