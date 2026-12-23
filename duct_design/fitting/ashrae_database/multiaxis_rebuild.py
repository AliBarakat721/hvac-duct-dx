"""Source-faithful reconstruction of ASHRAE multi-axis table points."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal, InvalidOperation
import re
import sqlite3
from typing import Any

MULTI_AXIS_IMPORT_REVISION = "ASHRAE_TBL_REPARSE_R1"
_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?")
_COLUMN_TOLERANCE = 4
_LABEL_TOLERANCE = 8


class MultiAxisTableRebuildError(ValueError):
    """The retained source text cannot be reconstructed without ambiguity."""


def _canonical_number(value: str) -> str:
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise MultiAxisTableRebuildError(f"Invalid numeric axis value {value!r}.") from exc
    if not number.is_finite():
        raise MultiAxisTableRebuildError(f"Non-finite axis value {value!r}.")
    if number == 0:
        return "0"
    return format(number.normalize(), "f")


def _segments(raw_text: str) -> list[list[str]]:
    result: list[list[str]] = []
    current: list[str] = []
    for line in raw_text.splitlines():
        if re.fullmatch(r"\s*={10,}\s*", line):
            result.append(current)
            current = []
        else:
            current.append(line)
    result.append(current)
    return result


def parse_multi_axis_block(
    raw_text: str,
    *,
    segment: int,
    column_variable: str,
    row_variable_1: str,
    row_variable_2: str,
) -> dict[str, Any]:
    """Parse one two-row-axis segment using source-header column positions."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise MultiAxisTableRebuildError("TblFile.RawText is missing.")
    segments = _segments(raw_text)
    if segment < 0 or segment >= len(segments):
        raise MultiAxisTableRebuildError(
            f"Source segment {segment} is unavailable ({len(segments)} segment(s))."
        )
    lines = segments[segment]

    column_header_index = None
    column_spans = []
    for index, line in enumerate(lines):
        if column_variable not in line:
            continue
        start = (
            line.find("->") + 2
            if "->" in line
            else line.find(column_variable) + len(column_variable)
        )
        spans = [match for match in _NUMBER.finditer(line) if match.start() >= start]
        if spans:
            column_header_index = index
            column_spans = spans
            break
    if column_header_index is None:
        raise MultiAxisTableRebuildError(
            f"Column header {column_variable!r} was not found."
        )

    column_keys = [_canonical_number(match.group()) for match in column_spans]
    column_ends = [match.end() for match in column_spans]
    row_header_index = next(
        (
            index
            for index in range(column_header_index + 1, len(lines))
            if row_variable_1 in lines[index] and row_variable_2 in lines[index]
        ),
        None,
    )
    if row_header_index is None:
        raise MultiAxisTableRebuildError("Two-axis row header was not found.")
    row_header = lines[row_header_index]
    row_1_position = row_header.find(row_variable_1) + len(row_variable_1)
    row_2_position = row_header.find(row_variable_2) + len(row_variable_2)
    if row_1_position < 0 or row_2_position < 0:
        raise MultiAxisTableRebuildError("Row-axis header positions are ambiguous.")

    offsets: list[int] = []
    for line in lines[row_header_index + 1 :]:
        matches = list(_NUMBER.finditer(line))
        aligned: dict[int, int] = {}
        for match in matches:
            column = min(
                range(len(column_ends)),
                key=lambda item: abs(match.end() - column_ends[item]),
            )
            if abs(match.end() - column_ends[column]) <= _COLUMN_TOLERANCE:
                aligned[column] = match.end() - column_ends[column]
        if len(aligned) == len(column_ends):
            offsets.extend(aligned.values())
    offset = sorted(offsets)[len(offsets) // 2] if offsets else 0

    current_axes: dict[str, str | None] = {
        row_variable_1: None,
        row_variable_2: None,
    }
    points: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    trailing_tokens_ignored = 0

    for line_number, line in enumerate(
        lines[row_header_index + 1 :], start=row_header_index + 2
    ):
        matches = list(_NUMBER.finditer(line))
        if not matches:
            continue
        data_cells: list[tuple[int, re.Match[str]]] = []
        row_labels: list[re.Match[str]] = []
        unaligned: list[tuple[str, int, int]] = []

        for match in matches:
            end = match.end()
            column = min(
                range(len(column_ends)),
                key=lambda item: abs(end - (column_ends[item] + offset)),
            )
            difference = abs(end - (column_ends[column] + offset))
            if difference <= _COLUMN_TOLERANCE:
                data_cells.append((column, match))
            elif end > column_ends[-1] + offset + _COLUMN_TOLERANCE:
                trailing_tokens_ignored += 1
            elif end < column_ends[0] + offset - _COLUMN_TOLERANCE:
                row_labels.append(match)
            else:
                unaligned.append((match.group(), match.start(), match.end()))

        if unaligned:
            issues.append(
                {"line": line_number, "reason": "unaligned numeric field", "tokens": unaligned}
            )
            continue
        if not data_cells:
            continue

        for match in row_labels:
            # Source row labels are right-aligned under their header tokens. Comparing
            # token end positions remains stable when values have different digit widths.
            distance_1 = abs(match.end() - row_1_position)
            distance_2 = abs(match.end() - row_2_position)
            if min(distance_1, distance_2) > _LABEL_TOLERANCE:
                issues.append(
                    {
                        "line": line_number,
                        "reason": "row label is not aligned with either row-variable header",
                        "token": match.group(),
                    }
                )
                continue
            if distance_1 == distance_2:
                issues.append(
                    {
                        "line": line_number,
                        "reason": "row label alignment is ambiguous",
                        "token": match.group(),
                    }
                )
                continue
            variable = row_variable_1 if distance_1 < distance_2 else row_variable_2
            current_axes[variable] = _canonical_number(match.group())

        if current_axes[row_variable_1] is None or current_axes[row_variable_2] is None:
            issues.append({"line": line_number, "reason": "missing row-axis coordinate"})
            continue

        seen_columns: set[int] = set()
        for column, match in data_cells:
            if column in seen_columns:
                issues.append(
                    {
                        "line": line_number,
                        "reason": "duplicate value for a source column",
                        "column": column_keys[column],
                    }
                )
                continue
            seen_columns.add(column)
            points.append(
                {
                    "RowKey1": current_axes[row_variable_1],
                    "RowKey2": current_axes[row_variable_2],
                    "ColKey": column_keys[column],
                    "Value": float(match.group()),
                }
            )

    coordinates = [
        (point["RowKey1"], point["RowKey2"], point["ColKey"])
        for point in points
    ]
    duplicates = [
        coordinate
        for coordinate, count in Counter(coordinates).items()
        if count > 1
    ]
    if duplicates:
        raise MultiAxisTableRebuildError(
            f"Source text contains {len(duplicates)} duplicate row/column coordinate(s)."
        )
    if issues:
        raise MultiAxisTableRebuildError(
            f"Source text contains {len(issues)} ambiguous row/column alignment(s)."
        )
    if not points:
        raise MultiAxisTableRebuildError("No numeric source points were recovered.")

    return {
        "points": tuple(points),
        "trailing_tokens_ignored": trailing_tokens_ignored,
    }


def build_multi_axis_overrides(
    connection: sqlite3.Connection,
) -> tuple[dict[int, tuple[dict[str, Any], ...]], dict[str, Any]]:
    """Build safe in-memory overrides; never write to the source SQLite file."""
    connection.row_factory = sqlite3.Row
    rows = connection.execute(
        """SELECT b.BlockID, b.Key, b.Segment, b.ColVar, b.RowVar1, b.RowVar2,
                  f.RawText
           FROM TblBlock b
           LEFT JOIN TblFile f ON f.Key=b.Key COLLATE NOCASE
           WHERE b.RowVar2 IS NOT NULL
           ORDER BY b.Key, b.Segment"""
    ).fetchall()
    overrides: dict[int, tuple[dict[str, Any], ...]] = {}
    unresolved: list[dict[str, Any]] = []
    points_restored = 0
    trailing_tokens_ignored = 0

    for block in rows:
        block_id = int(block["BlockID"])
        try:
            parsed = parse_multi_axis_block(
                block["RawText"],
                segment=int(block["Segment"]),
                column_variable=str(block["ColVar"] or ""),
                row_variable_1=str(block["RowVar1"] or ""),
                row_variable_2=str(block["RowVar2"] or ""),
            )
            existing = connection.execute(
                "SELECT Value FROM TblDataPoint WHERE BlockID=?",
                (block_id,),
            ).fetchall()
            old_values = Counter(round(float(row["Value"]), 9) for row in existing)
            new_values = Counter(
                round(float(point["Value"]), 9) for point in parsed["points"]
            )
            if len(parsed["points"]) < len(existing) or any(
                new_values[value] < count for value, count in old_values.items()
            ):
                raise MultiAxisTableRebuildError(
                    "Reconstructed source points do not preserve all existing numeric values."
                )
            overrides[block_id] = parsed["points"]
            points_restored += len(parsed["points"]) - len(existing)
            trailing_tokens_ignored += int(parsed["trailing_tokens_ignored"])
        except (MultiAxisTableRebuildError, TypeError, ValueError, KeyError) as exc:
            unresolved.append(
                {
                    "key": str(block["Key"]),
                    "segment": int(block["Segment"]),
                    "reason": str(exc),
                }
            )

    return overrides, {
        "revision": MULTI_AXIS_IMPORT_REVISION,
        "source_blocks": len(rows),
        "reparsed_blocks": len(overrides),
        "unresolved_blocks": len(unresolved),
        "points_restored": points_restored,
        "trailing_tokens_ignored": trailing_tokens_ignored,
        "unresolved": tuple(unresolved),
    }


__all__ = [
    "MULTI_AXIS_IMPORT_REVISION",
    "MultiAxisTableRebuildError",
    "parse_multi_axis_block",
    "build_multi_axis_overrides",
]
