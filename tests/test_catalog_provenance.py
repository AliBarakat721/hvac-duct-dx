from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from catalog_provenance import (
    CatalogDefinition,
    CatalogSourceSpec,
    aggregate_fingerprint,
    hash_catalog_sources,
    hash_file,
    normalized_source_path,
)


def test_hash_file_streams_large_source_and_reports_size(tmp_path):
    path = tmp_path / "large.bin"
    payload = (b"hvac-catalog-provenance\0" * 250_000) + b"tail"
    path.write_bytes(payload)

    result = hash_file(path, chunk_size=4096)

    assert result.sha256 == hashlib.sha256(payload).hexdigest()
    assert result.size_bytes == len(payload)


def test_hash_file_rejects_non_positive_chunk_size(tmp_path):
    path = tmp_path / "source.xlsx"
    path.write_bytes(b"x")
    with pytest.raises(ValueError, match="positive"):
        hash_file(path, chunk_size=0)


def test_normalized_paths_are_relative_to_root_when_possible(tmp_path):
    root = tmp_path / "repo"
    source = root / "data" / "catalog.xlsx"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"data")

    assert normalized_source_path(source, root=root) == "data/catalog.xlsx"


def test_aggregate_fingerprint_is_order_independent_and_sensitive_to_content():
    left = hash_catalog_sources(
        CatalogDefinition(
            "rt", "Carrier",
            (CatalogSourceSpec("a", Path("a")), CatalogSourceSpec("b", Path("b"))),
            ("rooftop_equipment_model",),
        ),
        root=Path.cwd(),
    )
    # Build synthetic, valid source rows to isolate the canonical reducer.
    from catalog_provenance import SourceDigest

    first = SourceDigest("a", "a", "a" * 64, 10, True)
    second = SourceDigest("b", "b", "b" * 64, 20, True)
    expected = aggregate_fingerprint("rt", [first, second])
    assert aggregate_fingerprint("rt", [second, first]) == expected
    assert aggregate_fingerprint(
        "rt", [first, SourceDigest("b", "b", "c" * 64, 20, True)]
    ) != expected
    # Missing required inputs do not produce a misleading aggregate digest.
    assert left.fingerprint is None


def test_multi_file_manifest_tracks_individual_hashes_and_aggregate(tmp_path):
    first = tmp_path / "50TFF.xlsx"
    second = tmp_path / "50TJ.xlsx"
    first.write_bytes(b"first rooftop source")
    second.write_bytes(b"second rooftop source")
    definition = CatalogDefinition(
        "rooftop",
        "Carrier",
        (CatalogSourceSpec("50tff", first), CatalogSourceSpec("50tj", second)),
        ("rooftop_equipment_model",),
    )

    manifest = hash_catalog_sources(definition, root=tmp_path)

    assert manifest.complete
    assert [source.path for source in manifest.sources] == ["50TFF.xlsx", "50TJ.xlsx"]
    assert [source.sha256 for source in manifest.sources] == [
        hashlib.sha256(first.read_bytes()).hexdigest(),
        hashlib.sha256(second.read_bytes()).hexdigest(),
    ]
    assert manifest.fingerprint == aggregate_fingerprint("rooftop", manifest.sources)


def test_required_missing_source_is_explicit_and_disables_aggregate(tmp_path):
    definition = CatalogDefinition(
        "rooftop", "Carrier",
        (CatalogSourceSpec("50tj", tmp_path / "missing.xlsx"),),
        ("rooftop_equipment_model",),
    )

    manifest = hash_catalog_sources(definition, root=tmp_path)

    assert manifest.fingerprint is None
    assert len(manifest.missing_required) == 1
    assert manifest.sources[0].status == "MISSING"
    assert manifest.sources[0].sha256 is None


def test_optional_missing_source_is_stable_but_explicit(tmp_path):
    definition = CatalogDefinition(
        "qdmt", "Carrier",
        (CatalogSourceSpec("override", tmp_path / "optional.json", required=False),),
        ("equipment_model",),
    )

    manifest = hash_catalog_sources(definition, root=tmp_path)

    assert manifest.fingerprint is not None
    assert not manifest.missing_required
    assert manifest.sources[0].status == "MISSING"
    assert manifest.sources[0].required is False


def test_inaccessible_source_is_not_treated_as_missing_or_verified(tmp_path, monkeypatch):
    path = tmp_path / "restricted.xlsx"
    path.write_bytes(b"data")
    original_open = Path.open

    def denied_open(self, *args, **kwargs):
        if self == path:
            raise PermissionError("access denied")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", denied_open)
    definition = CatalogDefinition(
        "test", "Maker", (CatalogSourceSpec("source", path),), ("table",),
    )

    manifest = hash_catalog_sources(definition, root=tmp_path)

    assert manifest.fingerprint is None
    assert len(manifest.inaccessible) == 1
    assert manifest.sources[0].status == "INACCESSIBLE"
    assert "PermissionError" in manifest.sources[0].error
