# Engineering reference PDF extraction

This tool harvests evidence from the SMACNA and Carrier PDF library into the
engineering JSON layout. It uses PyMuPDF text extraction and its table finder;
optional OCR is available for scanned pages.

## Run

From the repository root:

```bash
python -m duct_design.reference_extraction \
  --input ~/hvac_data/pdf_books_backup \
  --output duct_design/data/engineering
```

For scanned pages with no text layer (requires the Tesseract executable):

```bash
python -m duct_design.reference_extraction \
  --input ~/hvac_data/pdf_books_backup \
  --output duct_design/data/engineering \
  --ocr
```

## Safety and review contract

- Every PDF is fingerprinted with SHA-256 and listed in
  `sources/source_registry.json`.
- Candidates retain the source file, PDF page, a conservative printed-page
  hint, extracted text, raw table rows, and extraction method.
- The tool deliberately leaves `records` empty. Raw table cells are not
  reliable engineering values until column headings, units, footnotes,
  standard-air basis, reference velocity, geometry, edition, and applicability
  have been checked by an engineer.
- Candidates are marked `NEEDS_ENGINEERING_REVIEW` and must never be consumed
  by the duct sizing or pressure-loss engines.
- OCR is only a text-recovery fallback. It does not reconstruct numeric tables
  reliably; inspect the original PDF page whenever OCR or table detection is
  incomplete.
- Re-running the command regenerates the catalogs from the PDF directory.

The output catalog files are:

```
air_properties/air_density.json
air_properties/air_viscosity.json
friction/round_duct.json
friction/rectangular_duct.json
friction/equivalent_diameter.json
fittings/elbows.json
fittings/tees.json
fittings/wyes.json
fittings/transitions.json
fittings/reducers.json
fittings/dampers.json
design_criteria/velocity_limits.json
design_criteria/aspect_ratio.json
terminals/diffusers.json
terminals/grilles.json
sources/source_registry.json
```
