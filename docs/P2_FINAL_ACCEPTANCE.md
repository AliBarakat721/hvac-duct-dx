# P2 Final Acceptance

**Decision: GO — P2 ACCEPTED**

**Accepted P2 baseline:** `3f3646641ae14f6dd0d765fadfcc4c9a23af4a8d`
**Branch and remote:** `main` / `origin/main`
**Decision date:** 2026-12-07

P2 Final Acceptance is complete. The accepted baseline is the P2.4 regression-verification commit above; it was pushed to `origin/main` before this decision was recorded.

## Acceptance checklist

1. **P2.3 collection stability — satisfied.** Both the default and CADViewer-first pytest collection orders collected 941 tests. HVAC `main.App` and package-qualified CADViewer `Main` resolve to their intended, distinct source files in both import orders.
2. **Production dependencies — satisfied.** Root `pyproject.toml` and `requirements.txt` retain matching production dependencies, including Shapely and NetworkX. CADViewer’s nested runtime requirements declare OpenCV, and CI now installs them. Dependency resolution and `pip check` passed.
3. **P2.4 regression verification — satisfied.** The full suite completed with 935 passed, 6 skipped, 0 failed, and 0 errors. The skips and warnings are documented in `docs/P2.4_REGRESSION_VERIFICATION.md`.
4. **ProjectRoom geometry validation — satisfied.** Self-intersections are rejected; validation fails closed when Shapely is unavailable; tests confirm rejected edits do not mutate the accepted immutable room.
5. **Downstream placement support recalculation — satisfied.** Adding, modifying, and deleting holes recalculates area, geometry revision, and the support flag (`True → False → False → True`).
6. **Project session isolation — satisfied.** App-level tests verify session preservation through first save and same-project reopen, Save As rebinding, failed-open preservation, and clearing when another project is successfully opened.
7. **CAD geometry and holes — satisfied.** Metric geometry, area, hole preservation, and hole-aware support state are covered by ProjectRoom and integration tests.
8. **Embedded CAD Workspace with Diffuser Selection — satisfied.** Repository-wide regression tests passed; the CADViewer suite passed 183 tests, and the existing focused P2 integration group had passed 43 tests. The P2.4 changes did not alter CAD-to-Diffuser feature behavior.
9. **Existing Diffuser Selection behavior — satisfied.** The full regression suite, including existing diffuser signature, workflow, and application integration tests, passed.
10. **Legacy Room Designer — satisfied.** The accepted-room service remains additive and session-only; P2.4 did not change the legacy Room Designer implementation. Its existing tests passed in the full suite.
11. **Missing ceiling height — satisfied.** ProjectRoom acceptance preserves an unknown ceiling height as `None`; it is not inferred or defaulted.
12. **ProjectRoom as canonical accepted-room representation — satisfied.** Accepted rooms remain owned by `ProjectRoomService`; CADViewer remains the capture/editing layer.
13. **Unresolved P2-critical blockers — none.** No P2-critical regression or engineering blocker remains in the verification evidence.

## Non-blocking repository note

The repository-wide `ruff check .` step still reports 18 existing F401/F841 findings. Running Ruff on a clean archive of the P2.3 commit produced the same 18 findings; targeted Ruff checks for the changed production and P2 regression-test files pass. These pre-existing lint findings are recorded as separate cleanup work and are not P2-critical runtime or acceptance blockers. No tests or assertions were suppressed to obtain the passing suite.

## P3 gate

This formal GO authorizes beginning P3. P3 work was not included in the accepted P2 baseline and is not represented as complete by this document.
