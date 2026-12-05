"""Exception hierarchy for the catalog management layer.

All errors raised by :mod:`catalog` derive from :class:`CatalogError` so that
callers (UI, CLI, import pipeline) can distinguish catalog failures from
unrelated runtime problems.
"""
from __future__ import annotations


class CatalogError(Exception):
    """Base class for every catalog-layer failure."""


class CatalogSchemaError(CatalogError):
    """A canonical-schema definition or record violates the schema contract."""


class CatalogValidationError(CatalogError):
    """A record failed validation and cannot be stored."""

    def __init__(self, message: str, issues=()):
        super().__init__(message)
        self.issues = tuple(issues)


class CatalogRegistryError(CatalogError):
    """The registry rejected an operation (duplicate, unknown id, ...)."""


class CatalogImportError(CatalogError):
    """The import pipeline could not complete."""


class SourceFormatError(CatalogImportError):
    """The source file is unreadable, empty, or of an unsupported format."""


class MappingError(CatalogImportError):
    """A column mapping is missing, ambiguous, or references unknown columns."""


class DuplicateCatalogError(CatalogRegistryError):
    """A catalog id (and version) is already registered."""
