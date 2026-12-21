#!/usr/bin/env python3
"""Verify the Al-Andalosia 2026 source ZIP against its committed manifest."""
from __future__ import annotations

import argparse
import hashlib
import sys
import zipfile
from pathlib import Path

import fitz

from catalog.al_andalosia_2026 import load_dataset


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_archive(archive_path: Path, manifest: dict) -> list[str]:
    """Return all archive/PDF inventory mismatches without modifying files."""
    errors: list[str] = []
    archive_digest = sha256_bytes(archive_path.read_bytes())
    expected_archive = manifest["source_archive"]["sha256"]
    if archive_digest != expected_archive:
        errors.append(
            f"archive SHA-256 mismatch: expected {expected_archive}, got {archive_digest}"
        )

    expected = {
        item["filename"]: item for item in manifest["source_documents"]
    }
    found: dict[str, bytes] = {}
    with zipfile.ZipFile(archive_path) as archive:
        for member in archive.infolist():
            if not member.filename.lower().endswith(".pdf"):
                continue
            filename = Path(member.filename).name
            if filename in found:
                errors.append(f"duplicate PDF basename in ZIP: {filename}")
                continue
            found[filename] = archive.read(member)

    missing = sorted(set(expected) - set(found))
    unexpected = sorted(set(found) - set(expected))
    errors.extend(f"missing PDF: {name}" for name in missing)
    errors.extend(f"unexpected PDF: {name}" for name in unexpected)

    for filename in sorted(set(expected) & set(found)):
        metadata = expected[filename]
        payload = found[filename]
        digest = sha256_bytes(payload)
        if digest != metadata["sha256"]:
            errors.append(
                f"{filename}: SHA-256 mismatch; expected {metadata['sha256']}, got {digest}"
            )
        if len(payload) != metadata["size_bytes"]:
            errors.append(
                f"{filename}: size mismatch; expected {metadata['size_bytes']}, got {len(payload)}"
            )
        try:
            page_count = len(fitz.open(stream=payload, filetype="pdf"))
        except Exception as exc:  # PyMuPDF raises different exceptions for malformed PDFs.
            errors.append(f"{filename}: cannot open PDF: {exc}")
        else:
            if page_count != metadata["page_count"]:
                errors.append(
                    f"{filename}: page-count mismatch; expected {metadata['page_count']}, got {page_count}"
                )

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Al-Andalosia 2026 ZIP archive")
    parser.add_argument(
        "--manifest",
        type=Path,
        help="Optional manifest.json path; defaults to the packaged 2026 manifest",
    )
    args = parser.parse_args()

    if args.manifest:
        manifest = load_dataset(args.manifest)
    else:
        from catalog.al_andalosia_2026 import load_packaged_catalog

        _, manifest = load_packaged_catalog()

    errors = verify_archive(args.archive, manifest)
    if errors:
        print(f"FAILED: {len(errors)} archive verification issue(s)")
        for error in errors:
            print(f"- {error}")
        return 1

    print(
        "PASS: archive SHA-256, "
        f"{len(manifest['source_documents'])} PDF checksums, sizes and page counts verified."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
