# ASHRAE fitting database — source import revision

## Source preservation

The installed ashrae_duct.sqlite remains byte-for-byte unchanged. Its SHA-256 manifest continues to identify the supplied v4.0.0 source database. The database retains the original text of all 235 source .TBL files in TblFile.RawText; the raw text was compared with the uploaded source archive.

## Multi-axis table reconstruction

The original imported TblDataPoint data omitted row-axis slices in many two-row-axis tables. Runtime reconstruction now derives points from the retained source text and stores them in an in-memory override only. It never writes to the SQLite source file.

The parser expands source tabs before alignment and matches numeric row-label end positions to the right edge of the original RowVar1 and RowVar2 header tokens. It aligns data values with the column-header positions. Equal-distance row-label matches are rejected as ambiguous. It does not fill blank cells, extrapolate, or invent coefficients. A block is left unchanged and reported unresolved if source coordinates are duplicated or alignment is ambiguous.

Current source audit:
- 38 multi-axis source blocks examined.
- 36 blocks safely reconstructed.
- 21,217 additional source points restored in memory.
- 2 blocks remain unresolved because their source text produces duplicate coordinates: ED5-2 segment 1 and ED5-3 segment 2. They remain unavailable rather than choosing between conflicting source rows.
- 25 blocks form complete rectangular grids.
- 13 blocks remain sparse; the interpolation engine rejects incomplete grids.
- 4 blocks still have only one usable outer-axis coordinate.
- 163 declared foreign-key violations remain unchanged; these are a separate source-key/hierarchy audit, not SQLite file corruption.

## Traceability

Every evaluated ASHRAE result and bridged FittingCoefficient records:
- source database version,
- original SQLite SHA-256,
- source_import_revision = ASHRAE_TBL_REPARSE_R1.

Automatic resolver rules pin the import revision as well as the database SHA. Changing the parser therefore requires a deliberate resolver-rule review.

## Junction fitting limitation

Wye source records such as ED5-1 return separate Cb and Cs path coefficients. They can be negative and represent different flow paths. They must not be collapsed into one positive local-loss K for the entire junction. A future tee/wye resolver must model main and branch path losses separately and validate the correct reference velocity for each path.
