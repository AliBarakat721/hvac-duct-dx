# UI, Database, and Automated Duct Design Integration Acceptance

**Audit base:** `main` at `bfe035d03ebe214bfb323a0254783d955f01abe6`  
**Execution branch:** `audit/ui-database-automated-design-integration-20261221`  
**Purpose:** add a cross-layer regression gate without duplicating domain engines or changing engineering policy.

## Findings confirmed from the current main branch

1. The Duct Design Qt page calls `EngineeringWorkflowController.calculate_from_json()`, which delegates to `EngineeringOrchestrator`. The page renders the immutable calculation result and clears it when inputs are changed.
2. The network engine supports both `DuctShape.RECTANGULAR` and `DuctShape.ROUND`. The round path reuses the shared air-property and Darcy friction implementation.
3. The Project Networks workspace has a canonical P4 state setter and relationship-review actions. Existing workspace tests cover the state presentation and mapping guard behavior.
4. The packaged Al-Andalosia 2026 catalog has a separate validation and automatic-selection eligibility gate. Transcribed, unapproved data must remain ineligible.
5. The CI workflow runs Python 3.11 and 3.12, compile checks, database build/validation, the full pytest suite, real-DXF performance checks, Ruff, package builds, installed-wheel imports, and installed-wheel GUI startup/close.

## Added acceptance coverage

`tests/test_ui_database_automated_design_integration.py` adds:

- A real Qt **Calculate Network** action test using a ROUND duct segment. It checks the UI-to-controller-to-orchestrator-to-network-engine path, airflow conservation, round result type, diameter, and circular area.
- A packaged Al-Andalosia catalog test proving that a valid packaged dataset is not automatically selectable without explicit dataset approval and supplier/family approval.

These tests deliberately reuse production services and engines. They do not implement another sizing or catalog-selection path.

## Remaining gates (not represented as passed)

| Area | Required evidence before release |
|---|---|
| UI → canonical project data | Real project HAP/room/equipment/diffuser state through the project-network authoring and recalculation path, not only the manual JSON editor |
| Equipment → diffuser → terminal | Same canonical room/system/unit identities and selected operating-point airflow through UI, persistence, and report |
| Round duct workflow | User-facing shape selection, persisted round dimensions, P4 route recalculation, CAD drawing/export, and reopen parity |
| Database | Equipment SQLite validation plus ASHRAE database integrity, foreign-key reconciliation, source rights, and provenance review |
| Supply + Return fan circuit | P6.2 system-level path pairing, component inventory, fan-boundary evidence, and independent benchmark fixtures |
| CAD | Real drawing import, explicit room/terminal mapping, route constraints, generated geometry, export, and reopen acceptance |
| Desktop UI | Interactive Fedora smoke test at supported display scaling/resolutions |

## Safety and result-status rules

- A successful unit/CI run is software verification, not engineering certification.
- Missing pressure, terminal, fitting, fan, or manufacturer data remains unknown/incomplete; it is never replaced with zero.
- Al-Andalosia transcriptions remain review-only until explicit source verification and family approval.
- ASHRAE database presence does not resolve data-license or source-rights questions.
- Stale project fingerprints cannot be exported as current results.
- Do not merge this audit branch or declare production readiness until the exact-head CI and all applicable end-to-end gates pass.

## Commands mirrored by CI

```bash
python -m compileall -q .
python build_db.py
python build_db.py --validate-only
QT_QPA_PLATFORM=offscreen python -m pytest -q -rs
python -m ruff check .
python -m build --sdist --wheel
```
