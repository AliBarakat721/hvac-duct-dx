#!/usr/bin/env python3
"""Install the user-supplied ASHRAE fitting SQLite database locally."""
from __future__ import annotations

import argparse
import shutil
import sys
import zipfile
from pathlib import Path

from duct_design.fitting.database import AshraeFittingDatabase, AshraeDatabaseError

MEMBER = "hvac_database_fittings/%MAINDIR%/ashrae_duct.sqlite"
DEFAULT_DESTINATION = (
    Path.home() / ".local" / "share" / "hvac-duct-dx" / "ashrae_duct.sqlite"
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Path to hvac_database_.zip")
    parser.add_argument(
        "--destination", type=Path, default=DEFAULT_DESTINATION,
        help=f"Install location (default: {DEFAULT_DESTINATION})",
    )
    args = parser.parse_args(argv)
    if not args.archive.is_file():
        parser.error(f"Archive not found: {args.archive}")
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.destination.with_name(args.destination.name + ".installing")
    try:
        with zipfile.ZipFile(args.archive) as archive:
            try:
                info = archive.getinfo(MEMBER)
            except KeyError:
                parser.error(f"Archive does not contain {MEMBER}")
            if info.file_size < 100_000:
                parser.error("SQLite member is unexpectedly small; refusing installation")
            with archive.open(info) as source, temporary.open("wb") as target:
                shutil.copyfileobj(source, target)
        with AshraeFittingDatabase(temporary) as database:
            summary = database.audit_summary()
            digest = database.sha256
        temporary.replace(args.destination)
        checksum_path = args.destination.with_suffix(args.destination.suffix + ".sha256")
        checksum_temporary = checksum_path.with_name(checksum_path.name + ".installing")
        checksum_temporary.write_text(digest + "  " + args.destination.name + "\\n", encoding="ascii")
        checksum_temporary.replace(checksum_path)
    except (OSError, zipfile.BadZipFile, AshraeDatabaseError) as exc:
        temporary.unlink(missing_ok=True)
        print(f"ASHRAE database installation failed: {exc}", file=sys.stderr)
        return 2
    print(f"Installed: {args.destination}")
    for name, value in summary.items():
        print(f"{name}: {value}")
    print("Set HVAC_DX_ASHRAE_FITTING_DB to this path if using a custom location.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
