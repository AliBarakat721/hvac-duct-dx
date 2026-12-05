"""Catalog source provenance models and deterministic SHA-256 hashing.

This module deliberately performs no imports and mutates no database state. It
provides the stable source manifest used by the import-history and verification
layers while retaining the project's existing catalog identifiers.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class CatalogSourceSpec:
    """One named source file that contributes to a catalog import."""

    key: str
    path: Path
    required: bool = True


@dataclass(frozen=True)
class CatalogDefinition:
    """Catalog identity and source/table mapping using existing project keys."""

    catalog_id: str
    manufacturer: str
    sources: tuple[CatalogSourceSpec, ...]
    table_names: tuple[str, ...]
    legacy_hash_key: str | None = None
    legacy_loaded_key: str | None = None


@dataclass(frozen=True)
class HashedFile:
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class SourceDigest:
    key: str
    path: str
    sha256: str | None
    size_bytes: int | None
    required: bool
    status: str = "PRESENT"
    error: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "path": self.path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "required": self.required,
            "status": self.status,
            "error": self.error,
        }


@dataclass(frozen=True)
class SourceManifest:
    catalog_id: str
    manufacturer: str
    sources: tuple[SourceDigest, ...]
    fingerprint: str | None

    @property
    def missing_required(self) -> tuple[SourceDigest, ...]:
        return tuple(
            source for source in self.sources
            if source.required and source.status == "MISSING"
        )

    @property
    def inaccessible(self) -> tuple[SourceDigest, ...]:
        return tuple(
            source for source in self.sources
            if source.status == "INACCESSIBLE"
        )

    @property
    def complete(self) -> bool:
        return self.fingerprint is not None and not self.inaccessible

    def as_dict(self) -> dict[str, object]:
        return {
            "catalog_id": self.catalog_id,
            "manufacturer": self.manufacturer,
            "source_fingerprint": self.fingerprint,
            "sources": [source.as_dict() for source in self.sources],
        }


def hash_file(path: str | os.PathLike[str], *, chunk_size: int = 1024 * 1024) -> HashedFile:
    """Return a streaming SHA-256 digest and byte count for ``path``.

    File access exceptions intentionally propagate so callers can distinguish
    missing input from permission and other I/O failures.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer")
    digest = hashlib.sha256()
    size_bytes = 0
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(chunk_size), b""):
            digest.update(chunk)
            size_bytes += len(chunk)
    return HashedFile(digest.hexdigest(), size_bytes)


def normalized_source_path(path: Path, *, root: Path | None = None) -> str:
    """Normalize a path for provenance, preferring a stable root-relative form."""
    resolved = path.expanduser().resolve(strict=False)
    if root is not None:
        resolved_root = root.expanduser().resolve(strict=False)
        try:
            return resolved.relative_to(resolved_root).as_posix()
        except ValueError:
            pass
    return Path(os.path.normpath(str(resolved))).as_posix()


def aggregate_fingerprint(catalog_id: str, sources: Iterable[SourceDigest]) -> str:
    """Hash a canonical source manifest; input order cannot affect the result."""
    source_rows = [
        {
            "key": item.key,
            "path": item.path,
            "sha256": item.sha256,
            "size_bytes": item.size_bytes,
            "required": item.required,
            "status": item.status,
        }
        for item in sorted(sources, key=lambda item: (item.key, item.path))
    ]
    encoded = json.dumps(
        {"catalog_id": catalog_id, "sources": source_rows},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def hash_catalog_sources(
    definition: CatalogDefinition,
    *,
    root: Path | None = None,
) -> SourceManifest:
    """Hash every source in a catalog definition, retaining explicit failures.

    Optional absent files are represented in the fingerprint as absent inputs;
    a missing required file makes the aggregate fingerprint unavailable.
    Inaccessible files are always an error and also make it unavailable.
    """
    digests: list[SourceDigest] = []
    required_missing = False
    inaccessible = False
    for source in definition.sources:
        display_path = normalized_source_path(source.path, root=root)
        try:
            result = hash_file(source.path)
        except FileNotFoundError as exc:
            status = "MISSING"
            error = str(exc) or "Source file does not exist."
            if source.required:
                required_missing = True
            digests.append(SourceDigest(
                source.key, display_path, None, None, source.required,
                status, error,
            ))
        except OSError as exc:
            inaccessible = True
            digests.append(SourceDigest(
                source.key, display_path, None, None, source.required,
                "INACCESSIBLE", f"{type(exc).__name__}: {exc}",
            ))
        else:
            digests.append(SourceDigest(
                source.key, display_path, result.sha256, result.size_bytes,
                source.required,
            ))

    fingerprint = None
    if not required_missing and not inaccessible:
        fingerprint = aggregate_fingerprint(definition.catalog_id, digests)
    return SourceManifest(
        definition.catalog_id, definition.manufacturer, tuple(digests), fingerprint,
    )


def default_catalog_definitions(
    data_dir: Path,
    *,
    manual_overrides: Path | None = None,
) -> dict[str, CatalogDefinition]:
    """Return source mappings for the three catalogs already used by the app."""
    data_dir = Path(data_dir)
    # Keep fallback discovery aligned with the loader, which may consume CSV
    # exports instead of individual workbook sheets.
    try:
        from rooftop_loader import rooftop_source_specs
    except ImportError:  # pragma: no cover - Rooftop remains an optional loader
        rooftop_specs = tuple(
            (key, data_dir / filename, True)
            for key, filename in (
                ("50tff", "50TFFProductData_reviewed.xlsx"),
                ("50tj", "50TJProductData_extracted(1).xlsx"),
                ("50tjs", "50TJS_Product_Catalog_Complete_Database_corrected(1).xlsx"),
            )
        )
    else:
        rooftop_specs = rooftop_source_specs(data_dir)
    override_path = (
        Path(manual_overrides) if manual_overrides is not None
        else data_dir / "manual_unit_overrides.json"
    )
    return {
        "qdmt": CatalogDefinition(
            catalog_id="qdmt",
            manufacturer="Carrier / Miraco",
            sources=(
                CatalogSourceSpec(
                    "qdmt_workbook", data_dir / "Ceiling Concealed Ducted Split Systems.xlsx"),
                # This optional, project-maintained input is also consumed by
                # build_db.py and must not be hidden from provenance.
                CatalogSourceSpec("manual_unit_overrides", override_path, required=False),
            ),
            table_names=(
                "equipment_model", "airflow_point", "cooling_performance",
                "heating_performance", "sound_level",
            ),
            legacy_hash_key="qdmt_sha256",
            legacy_loaded_key=None,
        ),
        "miraco": CatalogDefinition(
            catalog_id="miraco",
            manufacturer="Carrier / Miraco",
            sources=(CatalogSourceSpec(
                "miraco_workbook",
                data_dir / "Carrier_Miraco_HVAC_Selection_Database_v3.xlsx",
            ),),
            table_names=(
                "miraco_equipment_model", "miraco_electrical_spec",
                "miraco_airflow_point", "miraco_cooling_performance",
                "miraco_heating_performance", "miraco_sound_level",
            ),
            legacy_hash_key="miraco_sha256",
            legacy_loaded_key="miraco_loaded",
        ),
        "rooftop": CatalogDefinition(
            catalog_id="rooftop",
            manufacturer="Carrier",
            sources=tuple(
                CatalogSourceSpec(key, path, required)
                for key, path, required in rooftop_specs
            ),
            table_names=(
                "rooftop_equipment_model", "rooftop_airflow_point",
                "rooftop_cooling_performance", "rooftop_heating_performance",
                "rooftop_electrical_spec", "rooftop_sound_level",
            ),
            legacy_hash_key=None,
            legacy_loaded_key="rooftop_loaded",
        ),
    }
