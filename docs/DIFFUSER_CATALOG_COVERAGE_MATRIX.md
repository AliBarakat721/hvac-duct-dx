# Al-Andalosia Air-Outlet Catalog Coverage Matrix

## Scope and source boundary

This inventory is based on the product-family index published on the official Al-Andalosia website and manufacturer-hosted catalogue PDFs. A product appearing in the manufacturer's selection guide confirms that the family exists; it does not establish that its performance curves, sound data, effective area, or pressure data are available for automatic selection.

Official manufacturer website: https://al-andalosia.com/

Official manufacturer-hosted catalogue URLs currently identified (retrievability varies; a URL alone is not proof that a controlled PDF revision has been archived):

- Square ceiling diffuser: https://al-andalosia.com/wp-content/uploads/catalog/1-Square-Ceiling-Diffuser.pdf
- Round ceiling diffuser: https://al-andalosia.com/wp-content/uploads/catalog/2-Round-Ceiling-Diffuser.pdf
- Swirl diffuser: https://al-andalosia.com/wp-content/uploads/catalog/3-Swirl-Diffuser.pdf
- Linear slot diffuser: https://al-andalosia.com/wp-content/uploads/catalog/5-Linear-Slot-Diffusers.pdf
- Register: https://al-andalosia.com/wp-content/uploads/catalog/8-Register.pdf

The manufacturer's hosted product index also lists perforated ceiling diffusers, linear ceiling diffusers, floor/perforated floor grilles, transfer grilles, linear bar grilles, jet nozzles, ball jet nozzles, drum jet nozzles, and disc valves. Do not infer a performance table or a model/size from the product index. During the live check, the Square URL resolved to the site's JavaScript catalogue shell, the Round URL returned no extractable text, the Swirl URL was recognized as a 16-page PDF, and the Linear Slot URL also returned no extractable text. The actual PDF bytes and revision/hash must be archived before transcribing performance values.

## Current application coverage

| Manufacturer family | Product category | Current normalized/runtime coverage | Automatic-selection status | Required work |
|---|---|---|---|---|
| Square ceiling diffuser | 4SCD, 3SCD | 4SCD/3SCD records exist; directional and acoustic evidence is incomplete | Restricted by record-level evidence gates | Complete source-page transcription, direction-specific flow, and validated acoustic/throw basis |
| Round ceiling diffuser | Circular supply CCD | Existing legacy calculator data and normalized records | Existing path; preserve source/status warnings | Reconcile the current controlled round catalogue and SI selection guide before replacing runtime arrays |
| Round ceiling diffuser | Circular return CCD | Return table records exist, but no published verified CFM/effective-area basis is currently available to the application | Disabled; fail closed | Obtain manufacturer airflow/effective-area definition or written confirmation; do not infer from gross neck area |
| Swirl diffuser | Swirl | Family listed by manufacturer; no normalized model/operating-point family in the current application | Not supported | Transcribe each model's dimensions, flow, pressure, sound, throw pattern, and adjustment conditions from its current PDF |
| Perforated ceiling diffuser | Perforated | Family listed by manufacturer; no normalized model/operating-point family in the current application | Not supported | Identify model variants and capture complete performance tables and plenum/neck conditions |
| Linear slot diffuser | Linear slot | Manufacturer-hosted PDF exists; no unified normalized family in the current selection engine | Not supported by ceiling-diffuser ranker | Add a separate linear-slot selection model with slot count, slot width, length, plenum, pattern, and per-length airflow |
| Linear ceiling diffuser | Linear ceiling | Family listed by manufacturer; no normalized family in the current selection engine | Not supported | Obtain current model-specific PDF and performance curves |
| Jet nozzle / ball jet / drum jet | Directional air terminals | Manufacturer product families; not represented as square/round ceiling diffusers | Not supported by ceiling-diffuser ranker | Add separate directional-terminal model with adjustable angle, throw definition, sound, pressure, and flow |

## Data rules

1. Keep model, family, neck/face geometry, operating-point velocity, airflow, pressure, throw, sound-power, and NC as separate fields.
2. Preserve each manufacturer's original unit, page number, document URL, and source-file SHA-256 where the actual file bytes are available.
3. Do not convert dB(A) to NC, LwA to LwNC, or sound power to room sound pressure without an explicitly supported calculation method.
4. Do not convert an ambiguous throw range into T50, T75, T100, or T150 until the terminal-velocity definition and measurement arrangement are established for that exact product family.
5. Do not use a supply-side effective area or flow curve for return products.
6. Do not infer directional side-flow from total CFM unless the manufacturer explicitly specifies an equal split for that exact model and operating point.
7. Product-family presence is not sufficient for selection. A family becomes selectable only after its complete required operating-point fields and applicability ranges are validated.
8. Keep VERIFIED, TRANSCRIBED, UNAVAILABLE, and UNVERIFIED distinct. A public manufacturer-hosted PDF is strong source provenance, but a field still needs an exact model/page/table mapping.

## Implementation sequence

1. Keep the current 4SCD/3SCD/CCD calculation path guarded by its evidence gates.
2. Add source-backed normalized records family by family; do not append incomplete rows to the active legacy arrays.
3. Implement separate selection services for swirl, perforated, linear-slot, linear-ceiling, and jet-terminal families. Their geometry and throw models are not interchangeable with square or circular ceiling diffusers.
4. Add tests for unit conversion, monotonicity, interpolation boundaries, missing fields, and no-extrapolation behavior for every family.
5. Connect each family through repository -> service -> UI -> report -> save/reload before enabling it in production.

## Explicit non-goals

- Do not fabricate missing catalog points.
- Do not use another manufacturer's curves to fill Al-Andalosia gaps.
- Do not treat a selection-guide product name as a complete engineering performance dataset.
- Do not silently change the current calculation source while the normalized and legacy contracts are being reconciled.