# Real CAD Engineering Acceptance

## Purpose

Use the checked-in `SchoolProjectEngineersHouse.dxf` drawing as a real-building acceptance fixture. This gate is intentionally separate from the synthetic DXF and synthetic routing tests.

The fixture is pinned by SHA-256:

```text
5ad7503093fe15da25a4a61772c50d7db7ff5f1fcb85ad222de16c65ed5ef7b2
```

## Implemented acceptance path

```text
Real DXF fixture
  -> production CadViewerAdapter import
  -> CADViewer room detection action
  -> production detection completion / preview dialog
  -> explicit checked-room acceptance
  -> CAD table selection
  -> CadViewerAdapter.candidates()
  -> ProjectRoomService.accept()
  -> canonical project_room_id + metric/provenance assertions
```

Run it from the repository root:

```bash
QT_QPA_PLATFORM=offscreen python -m pytest -q tests/test_real_cad_engineering_acceptance.py
```

The test runs the production room-detection operation inline only to make the Qt worker callback deterministic in CI. It retains the production detector, preview dialog, acceptance callback, adapter candidate conversion, and canonical room service. The modal preview is auto-accepted in the test to simulate the user's explicit confirmation.

## Engineering boundary

A detected CAD room is not automatically an engineering room relationship. The test asserts that a canonical project room is created only after acceptance and deliberately does not invent:

- HAP / engineering room identity matches;
- active System or Indoor Unit assignments;
- diffuser / grille identities or airflow values;
- Supply / Return network topology;
- source/sink coordinates, routing obstacles, elevations, or fitting coefficients.

Those must be supplied or confirmed by the user and then validated by the existing P4 relationship and P6 routing contracts.

## Remaining end-to-end gates

This first real-drawing gate does **not** claim the complete HVAC design cycle is proven. The next gates should use the same fixture and a persisted, reviewed set of user selections:

1. CAD room candidates -> explicit HAP / canonical room matching, including ambiguous and unmatched negative cases.
2. Confirmed equipment + room + terminal assignments -> P4 network handoff and airflow validation.
3. Confirmed supply/return topology + real drawing obstacle layers -> P6 spatial routing.
4. Route package -> merged DXF export -> re-import -> geometry, identity, relationship, and stale-result checks.
5. Save -> fresh process reopen -> recalculate -> report/export parity.

No synthetic coordinate or airflow should be presented as a measured value from the school drawing. If the drawing does not contain the required HVAC entities, the test must report the missing user input instead of fabricating it.
