"""Read-only SQLite repository and equation orchestration for ASHRAE fittings."""
from __future__ import annotations
import ast
import hashlib
import re
import sqlite3
from pathlib import Path
from typing import Any, Mapping
from .multiaxis_rebuild import MULTI_AXIS_IMPORT_REVISION, build_multi_axis_overrides
from .models import (
    AshraeDatabaseError, AshraeEvaluationError, AshraeEvaluation, AshraeFitting,
    AshraeInput, AshraeOutput, default_database_path, _REQUIRED_TABLES,
)
from .interpolation import _finite_number, _interpolate_table
from .expression import _ExpressionEvaluator

class AshraeFittingDatabase:
    """Read-only repository for the normalized ASHRAE fitting catalog."""

    def __init__(self, database_path: str | Path | None = None):
        path = Path(database_path).expanduser().resolve() if database_path else default_database_path()
        if path is None or not path.is_file():
            raise AshraeDatabaseError(
                "ASHRAE fitting database not found. Set HVAC_DX_ASHRAE_FITTING_DB "
                "to the supplied ashrae_duct.sqlite file."
            )
        self.path = path
        uri = path.as_uri() + "?mode=ro"
        try:
            self._connection = sqlite3.connect(uri, uri=True)
            self._connection.row_factory = sqlite3.Row
            self._connection.execute("PRAGMA query_only=ON")
            integrity = self._connection.execute("PRAGMA integrity_check").fetchone()
            if integrity is None or str(integrity[0]).lower() != "ok":
                detail = str(integrity[0]) if integrity else "no integrity result"
                raise AshraeDatabaseError(
                    f"ASHRAE database failed SQLite integrity_check: {detail}"
                )
            tables = {
                row[0] for row in self._connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            missing = (_REQUIRED_TABLES | {"Version"}) - tables
            if missing:
                raise AshraeDatabaseError(
                    "Unsupported ASHRAE database schema; missing tables: "
                    + ", ".join(sorted(missing))
                )
            version = self._connection.execute(
                "SELECT Version FROM Version LIMIT 1"
            ).fetchone()
            self.version = str(version[0]).strip() if version and version[0] is not None else ""
            if not self.version:
                raise AshraeDatabaseError("ASHRAE database Version table is empty.")
            digest = hashlib.sha256()
            with path.open("rb") as source_file:
                for chunk in iter(lambda: source_file.read(1024 * 1024), b""):
                    digest.update(chunk)
            self.sha256 = digest.hexdigest()
            checksum_path = path.with_suffix(path.suffix + ".sha256")
            if checksum_path.is_file():
                manifest_fields = checksum_path.read_text(encoding="ascii").strip().split()
                if not manifest_fields or not re.fullmatch(r"[0-9a-fA-F]{64}", manifest_fields[0]):
                    raise AshraeDatabaseError("ASHRAE database checksum manifest is malformed.")
                expected_digest = manifest_fields[0].lower()
                if expected_digest != self.sha256:
                    raise AshraeDatabaseError(
                        "ASHRAE database SHA-256 does not match its installed checksum manifest."
                    )
            self.import_revision = MULTI_AXIS_IMPORT_REVISION
            self._multi_axis_overrides, self._multi_axis_rebuild_report = build_multi_axis_overrides(self._connection)
        except AshraeDatabaseError:
            if hasattr(self, "_connection"):
                self._connection.close()
            raise
        except (sqlite3.Error, OSError) as exc:
            if hasattr(self, "_connection"):
                self._connection.close()
            raise AshraeDatabaseError(f"Cannot open ASHRAE database: {exc}") from exc

    def audit_summary(self) -> dict[str, Any]:
        """Return source-data completeness counts without modifying the database."""
        leaf_count = int(self._one(
            "SELECT COUNT(*) FROM Menu m WHERE EXISTS (SELECT 1 FROM Input i WHERE i.Key=m.Key COLLATE NOCASE)"
        )[0])
        missing_output = int(self._one(
            """SELECT COUNT(*) FROM Menu m
               WHERE EXISTS (SELECT 1 FROM Input i WHERE i.Key=m.Key COLLATE NOCASE)
                 AND NOT EXISTS (SELECT 1 FROM Output o WHERE o.Key=m.Key COLLATE NOCASE)"""
        )[0])
        missing_equation = int(self._one(
            """SELECT COUNT(*) FROM Menu m
               WHERE EXISTS (SELECT 1 FROM Input i WHERE i.Key=m.Key COLLATE NOCASE)
                 AND NOT EXISTS (SELECT 1 FROM Equation e WHERE e.Key=m.Key COLLATE NOCASE AND e.Equation IS NOT NULL)"""
        )[0])
        multi_axis_blocks = self._all(
            "SELECT BlockID FROM TblBlock WHERE RowVar2 IS NOT NULL"
        )
        incomplete_multiaxis = 0
        sparse_multiaxis = 0
        full_grid_multiaxis = 0
        for block_row in multi_axis_blocks:
            block_id = int(block_row["BlockID"])
            points = self._multi_axis_overrides.get(block_id)
            if points is None:
                points = self._all(
                    "SELECT RowKey1, RowKey2, ColKey, Value FROM TblDataPoint WHERE BlockID=?",
                    (block_id,),
                )
            row_1 = {str(point["RowKey1"]) for point in points}
            row_2 = {str(point["RowKey2"]) for point in points}
            columns = {str(point["ColKey"]) for point in points}
            if len(row_2) <= 1:
                incomplete_multiaxis += 1
            expected_points = len(row_1) * len(row_2) * len(columns)
            if expected_points != len(points):
                sparse_multiaxis += 1
            else:
                full_grid_multiaxis += 1
        available_tables = {
            str(row[0]) for row in self._connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        # These are logical key relationships in the supplied source schema;
        # they may not be declared as SQLite FOREIGN KEY constraints.
        # Drawing is optional in reduced exports and test fixtures.
        key_tables = tuple(
            table for table in ("Input", "Output", "Equation", "Drawing", "TblFile", "TblBlock")
            if table in available_tables
        )
        menu_key_orphans_exact_case = {
            table: int(self._one(
                f"SELECT COUNT(*) FROM {table} child "
                "LEFT JOIN Menu parent ON parent.Key=child.Key "
                "WHERE child.Key IS NOT NULL AND parent.Key IS NULL"
            )[0])
            for table in key_tables
        }
        menu_key_orphans = {
            table: int(self._one(
                f"SELECT COUNT(*) FROM {table} child "
                "LEFT JOIN Menu parent ON parent.Key=child.Key COLLATE NOCASE "
                "WHERE child.Key IS NOT NULL AND parent.Key IS NULL"
            )[0])
            for table in key_tables
        }
        case_only_key_references_by_table = {
            table: menu_key_orphans_exact_case[table] - menu_key_orphans[table]
            for table in key_tables
        }
        declared_fk_violations = []
        case_only_fk_references = 0
        malformed_fk_references = 0
        unresolved_fk_references = 0
        fk_key_tables = {"Input", "Output", "Equation", "Drawing", "TblFile"}
        for row in self._all("PRAGMA foreign_key_check"):
            table = str(row["table"])
            key = None
            if table in fk_key_tables and row["rowid"] is not None:
                key_row = self._one(
                    f"SELECT Key FROM {table} WHERE rowid=?", (row["rowid"],)
                )
                key = (
                    str(key_row["Key"])
                    if key_row is not None and key_row["Key"] is not None
                    else None
                )
            exact_match = bool(
                self._one("SELECT 1 FROM Menu WHERE Key=?", (key,))
            ) if key is not None else False
            casefold_match = bool(
                self._one("SELECT 1 FROM Menu WHERE Key=? COLLATE NOCASE", (key,))
            ) if key is not None else False
            if casefold_match and not exact_match:
                case_only_fk_references += 1
            elif not casefold_match:
                if key is None or len(key.strip()) <= 1:
                    malformed_fk_references += 1
                else:
                    unresolved_fk_references += 1
            declared_fk_violations.append(
                {
                    "table": table,
                    "rowid": row["rowid"],
                    "parent": str(row["parent"]),
                    "fkid": int(row["fkid"]),
                    "key": key,
                    "case_insensitive_menu_match": casefold_match and not exact_match,
                }
            )
        menu_parent_orphans_exact_case = int(self._one(
            """SELECT COUNT(*) FROM Menu child
               LEFT JOIN Menu parent ON parent.Key=child.Parent
               WHERE child.Parent IS NOT NULL AND parent.Key IS NULL"""
        )[0])
        menu_parent_orphans = int(self._one(
            """SELECT COUNT(*) FROM Menu child
               LEFT JOIN Menu parent ON parent.Key=child.Parent COLLATE NOCASE
               WHERE child.Parent IS NOT NULL AND parent.Key IS NULL"""
        )[0])
        casefold_duplicate_menu_keys = self._all(
            """SELECT lower(Key) AS normalized_key, COUNT(*) AS key_count
               FROM Menu GROUP BY lower(Key) HAVING COUNT(*) > 1"""
        )
        return {
            "version": self.version,
            "tables_present": tuple(sorted(available_tables)),
            "sha256": self.sha256,
            "fitting_leaves": leaf_count,
            "fittings_missing_outputs": missing_output,
            "fittings_missing_equations": missing_equation,
            "incomplete_multi_axis_table_blocks": incomplete_multiaxis,
            "sparse_multi_axis_table_blocks": sparse_multiaxis,
            "full_grid_multi_axis_table_blocks": full_grid_multiaxis,
            "multi_axis_rebuild": self._multi_axis_rebuild_report,
            "source_import_revision": self.import_revision,
            "menu_key_orphans_by_table": menu_key_orphans,
            "menu_key_orphan_count": sum(menu_key_orphans.values()),
            "menu_key_orphans_exact_case_by_table": menu_key_orphans_exact_case,
            "menu_key_orphan_exact_case_count": sum(menu_key_orphans_exact_case.values()),
            "case_only_menu_key_references_by_table": case_only_key_references_by_table,
            "menu_parent_orphans": menu_parent_orphans,
            "menu_parent_orphans_exact_case": menu_parent_orphans_exact_case,
            "casefold_duplicate_menu_key_groups": len(casefold_duplicate_menu_keys),
            "casefold_duplicate_menu_key_entries": sum(int(row["key_count"]) for row in casefold_duplicate_menu_keys),
            "declared_foreign_key_violations": len(declared_fk_violations),
            "declared_foreign_key_violation_breakdown": {
                "total": len(declared_fk_violations),
                "case_only_menu_key_references": case_only_fk_references,
                "malformed_key_references": malformed_fk_references,
                "unresolved_menu_key_references": unresolved_fk_references,
            },
            "declared_foreign_key_violation_details": declared_fk_violations,
        }

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "AshraeFittingDatabase":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _one(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        return self._connection.execute(sql, params).fetchone()

    def _all(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        return list(self._connection.execute(sql, params).fetchall())

    def categories(self, parent: str | None = None) -> list[dict[str, Any]]:
        if parent is None:
            rows = self._all(
                'SELECT Key, Label, Title1, "Order" FROM Menu '
                'WHERE Parent IS NULL ORDER BY "Order", Key'
            )
        else:
            parent = self.get_fitting(parent).key
            rows = self._all(
                'SELECT Key, Label, Title1, "Order" FROM Menu '
                'WHERE Parent=? ORDER BY "Order", Key', (parent,)
            )
        return [dict(row) for row in rows]

    def _menu_row(self, key: str) -> sqlite3.Row | None:
        """Resolve exact keys first; reject ambiguous case-insensitive fallbacks."""
        exact = self._one("SELECT Key, Parent, Label, Title1, Title2 FROM Menu WHERE Key=?", (key,))
        if exact is not None:
            return exact
        matches = self._all("SELECT Key, Parent, Label, Title1, Title2 FROM Menu WHERE Key=? COLLATE NOCASE", (key,))
        if len(matches) > 1:
            raise AshraeDatabaseError(f"Ambiguous ASHRAE Menu key {key!r}: multiple keys differ only by case.")
        return matches[0] if matches else None

    def get_fitting(self, key: str) -> AshraeFitting:
        row = self._menu_row(key)
        if row is None:
            raise KeyError(f"Unknown ASHRAE fitting key: {key}")
        canonical_key = str(row["Key"])
        path: list[str] = [str(row["Label"])]
        parent_key = row["Parent"]
        seen = {canonical_key}
        while parent_key:
            parent_key = str(parent_key)
            if parent_key in seen:
                raise AshraeDatabaseError(f"Cycle in ASHRAE Menu hierarchy at {parent_key}")
            seen.add(parent_key)
            ancestor = self._menu_row(parent_key)
            if ancestor is None:
                raise AshraeDatabaseError(f"Broken ASHRAE Menu hierarchy for {canonical_key}: parent key {parent_key!r} does not exist")
            path.append(str(ancestor["Label"]))
            parent_key = ancestor["Parent"]
        return AshraeFitting(key=canonical_key, label=str(row["Label"]), title=row["Title1"], description=row["Title2"], path=tuple(reversed(path)))

    def search(self, text: str, limit: int = 50) -> list[AshraeFitting]:
        if not isinstance(limit, int) or not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        term = f"%{text.strip()}%"
        rows = self._all(
            """SELECT m.Key FROM Menu m
               WHERE EXISTS (SELECT 1 FROM Input i WHERE i.Key=m.Key COLLATE NOCASE)
                 AND (m.Key LIKE ? OR m.Label LIKE ? OR m.Title1 LIKE ? OR m.Title2 LIKE ?)
               ORDER BY m.Key LIMIT ?""",
            (term, term, term, term, limit),
        )
        return [self.get_fitting(str(row["Key"])) for row in rows]

    def fitting_inputs(self, key: str) -> list[AshraeInput]:
        key = self.get_fitting(key).key
        rows = self._all(
            """SELECT Variable, Prompt, IPUnitID, SIUnitID, IPDefault, SIDefault,
                      IPMinimum, IPMaximum, SIMinimum, SIMaximum
               FROM Input WHERE Key=? ORDER BY CASE WHEN "Order" IS NULL THEN 1 ELSE 0 END, "Order", InputID""", (key,)
        )
        return [AshraeInput(
            variable=str(r["Variable"]), prompt=str(r["Prompt"] or ""),
            ip_unit=r["IPUnitID"], si_unit=r["SIUnitID"],
            ip_default=r["IPDefault"], si_default=r["SIDefault"],
            ip_minimum=r["IPMinimum"], ip_maximum=r["IPMaximum"],
            si_minimum=r["SIMinimum"], si_maximum=r["SIMaximum"],
        ) for r in rows]

    def fitting_outputs(self, key: str) -> list[AshraeOutput]:
        key = self.get_fitting(key).key
        rows = self._all(
            """SELECT Variable, Prompt, IPUnitID, SIUnitID
               FROM Output WHERE Key=? ORDER BY CASE WHEN "Order" IS NULL THEN 1 ELSE 0 END, "Order", OutputID""", (key,)
        )
        return [AshraeOutput(
            variable=str(r["Variable"]), prompt=str(r["Prompt"] or ""),
            ip_unit=r["IPUnitID"], si_unit=r["SIUnitID"],
        ) for r in rows if r["Variable"]]

    def evaluate(
        self, key: str, values: Mapping[str, float], *, imperial: bool = True
    ) -> AshraeEvaluation:
        """Evaluate ordered equations using an AST allow-list; no eval/exec is used."""
        fitting = self.get_fitting(key)
        key = fitting.key
        specs = self.fitting_inputs(key)
        if not isinstance(values, Mapping):
            raise AshraeEvaluationError("ASHRAE inputs must be supplied as a variable-to-value mapping.")
        expected_names = {spec.variable for spec in specs}
        supplied_names = {str(name) for name in values}
        unknown_names = supplied_names - expected_names
        if unknown_names:
            raise AshraeEvaluationError(
                "Unknown ASHRAE input variable(s): " + ", ".join(sorted(unknown_names))
            )
        if len(supplied_names) != len(values):
            raise AshraeEvaluationError("ASHRAE input variable names must be unique after string normalization.")
        supplied = {str(k): _finite_number(v, f"input {k}") for k, v in values.items()}
        variables: dict[str, float] = {}
        for spec in specs:
            if spec.variable in supplied:
                value = supplied[spec.variable]
            else:
                default = spec.ip_default if imperial else spec.si_default
                if default is None:
                    raise AshraeEvaluationError(
                        f"Missing required input {spec.variable} ({spec.prompt}) for {key}"
                    )
                value = float(default)
            lower = spec.ip_minimum if imperial else spec.si_minimum
            upper = spec.ip_maximum if imperial else spec.si_maximum
            if lower is not None and value < lower:
                raise AshraeEvaluationError(f"{spec.variable} is below its database minimum ({lower})")
            if upper is not None and value > upper:
                raise AshraeEvaluationError(f"{spec.variable} is above its database maximum ({upper})")
            variables[spec.variable] = value
        constants = self._all("SELECT Variable, IPValue, SIValue FROM Constants")
        for item in constants:
            value = item["IPValue"] if imperial else item["SIValue"]
            if value is not None:
                variables[str(item["Variable"])] = float(value)
        equations = self._all(
            'SELECT "Order", Equation FROM Equation WHERE Key=? COLLATE NOCASE '
            'AND Equation IS NOT NULL ORDER BY CASE WHEN "Order" IS NULL THEN 1 ELSE 0 END, "Order", EquationID', (key,)
        )
        for row in equations:
            equation = str(row["Equation"]).strip()
            if not equation or "=" not in equation:
                raise AshraeEvaluationError(
                    f"Malformed equation record for {key}: {equation!r}"
                )
            lhs, expression = equation.split("=", 1)
            name = lhs.strip()
            if not re.fullmatch(r"[A-Za-z_]\w*", name) or not expression.strip():
                raise AshraeEvaluationError(
                    f"Malformed equation assignment for {key}: {equation!r}"
                )
            try:
                normalized_expression = re.sub(
                    r"\b([A-Za-z_]\w*)\s*\[", r"\1(", expression.strip()
                ).replace("]", ")")
                tree = ast.parse(normalized_expression, mode="eval")
                result = _ExpressionEvaluator(
                    variables=variables, database=self, fitting_key=key,
                    imperial=imperial,
                ).visit(tree.body)
            except AshraeEvaluationError:
                raise
            except Exception as exc:
                raise AshraeEvaluationError(
                    f"Failed equation {name} for {key}: {equation}: {exc}"
                ) from exc
            variables[name] = _finite_number(result, f"equation {name}")
        output_specs = self.fitting_outputs(key)
        if not output_specs:
            raise AshraeEvaluationError(f"No output definitions are available for ASHRAE fitting {key}.")
        missing_outputs = [
            item.variable for item in output_specs if item.variable not in variables
        ]
        if missing_outputs:
            raise AshraeEvaluationError(
                f"ASHRAE evaluation for {key} did not produce required output(s): "
                + ", ".join(missing_outputs)
            )
        outputs = {
            item.variable: variables[item.variable]
            for item in output_specs
        }
        units = {
            item.variable: item.ip_unit if imperial else item.si_unit
            for item in output_specs
        }
        candidates = [name for name in ("Co", "K", "Cb", "Cs") if name in outputs]
        coefficient_variable = candidates[0] if len(candidates) == 1 else None
        pressure_variable = next(
            (name for name in ("Po", "P", "DP") if name in outputs), None
        )
        return AshraeEvaluation(
            fitting=fitting, inputs={s.variable: variables[s.variable] for s in specs},
            outputs=outputs, units=units,
            coefficient_variable=coefficient_variable,
            coefficient_value=outputs.get(coefficient_variable) if coefficient_variable else None,
            pressure_loss_variable=pressure_variable,
            pressure_loss_value=outputs.get(pressure_variable) if pressure_variable else None,
            source_version=self.version,
            input_units={
                spec.variable: spec.ip_unit if imperial else spec.si_unit
                for spec in specs
            },
            unit_system="IP" if imperial else "SI",
            source_sha256=self.sha256,
            source_import_revision=self.import_revision,
        )

    def _table_value(
        self, fitting_key: str, segment: int, x: float, y: float | None,
        z: float | None = None, imperial: bool = True,
    ) -> float:
        block = self._one(
            """SELECT b.BlockID, b.OutputVariable, b.ColVar, b.RowVar1, b.RowVar2
               FROM TblBlock b WHERE b.Key=? AND b.Segment=?""",
            (fitting_key, segment - 1),
        )
        if block is None:
            raise AshraeEvaluationError(
                f"Coefficient table segment {segment} not found for {fitting_key}"
            )
        points = self._multi_axis_overrides.get(int(block["BlockID"]))
        if points is None:
            points = self._all(
                "SELECT RowKey1, RowKey2, ColKey, Value FROM TblDataPoint WHERE BlockID=?",
                (block["BlockID"],),
            )
        if not points:
            raise AshraeEvaluationError(f"Coefficient table for {fitting_key} is empty")
        if block["RowVar2"]:
            distinct_outer = len({str(point["RowKey2"]) for point in points})
            if distinct_outer <= 1:
                raise AshraeEvaluationError(
                    f"Source table {fitting_key} segment {segment} is incomplete: "
                    f"{block['RowVar2']} has only one stored coordinate; no interpolation is allowed"
                )
        return _interpolate_table(points, x, y, z, imperial=imperial)
