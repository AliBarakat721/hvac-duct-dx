# Data sources and redistribution policy

The SQLite database and workbook files in `data/` are application inputs, not
part of the Python source license. Before a public release, the repository owner
must confirm the right to redistribute each manufacturer workbook and extracted
reference text. If a source is only licensed for internal use, keep it outside
the public repository and pass it to `build_db.py` with `--qdmt-xlsx` or the
other source options.

HAP reports in `tests/hap/fixtures/` must be anonymized and limited to data that
can legally be shared. Do not add customer names, project addresses, serial
numbers, or proprietary manuals. The engineering notes cite standards and
manufacturer material for traceability; they do not grant redistribution rights
to those sources.

## Retained source references

- `data/50TJS_Product_Catalog_Complete_Database_corrected(1).xlsx` is read by
  `rooftop_loader.py` and is retained under its current name so the loader and
  source-provenance record continue to identify the same input.
- `extracted/smacna_duct_design.txt` and `extracted/catalog_diffuser.txt` are
  cited by engineering documentation. The Al-Andalosia `diffuser.pdf` source
  is identified by SHA-256
  `c480f40b21f2ee589adf47dd92a50c1212ec4214b8de3e284df6e978d9f41d09`; its
  binary is intentionally not committed pending redistribution-rights
  confirmation. `extracted/slices/ashrae_ch57.txt` is named as the source for
  catalog data in `catalog_data.py`.
- The user-supplied ASHRAE Duct Fitting Database v4.0.0 (`ashrae_duct.sqlite`,
  accompanying `.TBL`/drawing archive, and exported CSV tables) is accessed
  through `duct_design.fitting.database`. It is installed locally by
  `scripts/install_ashrae_fitting_db.py` and is not committed until its source
  redistribution rights are confirmed. The normalized SQLite file is the
  runtime input; exported CSV files are not separately loaded.

Unreferenced extracted text files and unused CADViewer screenshot assets were
removed after checking tracked code, tests, package configuration, manifests,
CI, and documentation. No Git history was rewritten. Redistribution rights for
the retained manufacturer and standards/catalog source material remain
unverified and require owner confirmation before release.
