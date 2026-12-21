# Catalog Approval & Audit Trail

## Purpose

This layer separates three states that must never be conflated:

1. **Owner source review** — transcription reconciled against a specific source document and row provenance.
2. **Supplier verification** — written confirmation from the manufacturer for a controlled source revision, including its test basis and the definitions used for pressure, acoustic ratings, and throw.
3. **Family engineering approval** — independent approval of one diffuser family against that exact supplier-confirmed source revision.

A source row being present, structurally valid, or owner-reviewed is not an approval.

## Source identity

Every approval is bound to all three identifiers:

- `source_revision`: controlled revision identifier supplied/confirmed by the manufacturer.
- `source_sha256`: SHA-256 computed inside the ledger from the exact source archive/document bytes. A caller-provided digest is not accepted.
- `dataset_fingerprint`: deterministic SHA-256 of the normalized dataset content.

The archive digest and normalized dataset fingerprint are intentionally separate. Both are computed internally: the archive digest from exact source bytes and the dataset fingerprint from the actual normalized dataset mapping. Callers cannot substitute claimed hash strings. A changed archive or a changed transcription invalidates the previous approval.

`catalog.approval.dataset_fingerprint(dataset)` computes the deterministic JSON fingerprint. It rejects non-finite JSON numbers rather than silently hashing non-standard JSON.

## Approval sequence

For each `(catalog_id, family)`:

1. Register the current source identity with `CatalogApprovalLedger.register_source_revision(..., source_bytes=...)`. The ledger hashes the exact non-empty source archive/document bytes and serializes the supplied normalized dataset to compute its fingerprint; callers cannot supply claimed hash strings.
2. Record written supplier confirmation with `record_supplier_verification(...)`. The record requires a supplier reference, confirmed supplier revision, performance test basis, definitions confirmed, and at least one evidence reference.
3. Record the independent engineering decision with `approve_family(...)`. This is rejected unless supplier verification exists for the exact family and exact source identity.
4. Query `is_approved_for_selection(...)` at the selection boundary. It returns true only when both stages match the currently registered source identity and the approval record is active.

Re-recording supplier verification resets the family engineering approval. This prevents a new supplier statement from silently inheriting an older engineering decision.

## Source drift and invalidation

Calling `register_source_revision` with a changed revision, archive digest, or dataset fingerprint invalidates every supplier-verified or engineering-approved family record for that catalog. The invalidation is recorded with the previous and current source identities and affected families. The old evidence and approval rows are retained for audit; they are not overwritten or deleted.

## Audit integrity

`catalog_approval_audit` is append-only at the SQLite level (UPDATE and DELETE triggers reject mutations). Each event contains the actor, UTC timestamp, event type, family, source identity, detail payload, previous event hash, and its own SHA-256 hash. `verify_audit_chain()` checks the complete ordered chain.

The hash chain is tamper-evident within the database; it is not a substitute for external immutable backups or access controls over the SQLite file.

## Safety boundary for the Al-Andalosia 2026 catalog

The 2026 catalog remains disabled. This approval ledger does not change the packaged manifest, promote operating points, or claim that the supplier has verified any value. The current source archive revision remains unconfirmed by the manufacturer. No catalog family is automatically released by creating the ledger tables.

The existing automatic-selection gate from PR #147 remains fail-closed: each operating point still needs explicit `automatic_selection_approved is True`, `family_engine_approved is True`, and verified status; interpolation requires both bracketing points to pass. The approval ledger provides the traceable evidence and family decision state that a later runtime/UI integration must consult before setting those selection flags.

## Persistence and integration

The ledger accepts an application-owned writable SQLite connection and creates additive approval/audit tables. Supplier verification and family engineering approval must use distinct stable actor identities; case and surrounding whitespace do not create a distinct identity. The archive SHA-256 and normalized dataset fingerprint are both computed from the exact source bytes and dataset mapping passed at ingestion. It does not open, select, or mutate an application database path implicitly. The application integration must pass the same writable database connection used for catalog governance, rather than writing to a packaged read-only database or creating a second registry.

The runtime integration borrows the existing application-owned writable SQLite connection from `ProjectEquipmentContext.database_connection` (or the equivalent explicit `approval_connection` argument to `run_room_diffuser_selection`). That exact connection is passed to `CatalogApprovalLedger` by `DiffuserSelectionService`, so no second registry/database is created. The ledger uses savepoints and does not change the connection's row factory or commit an outer application transaction; the application retains connection and transaction ownership. The selection engine queries the ledger for the exact catalog, family, source revision, source bytes, and normalized dataset fingerprint before promoting any 2026 operating point to verified/approved state. Missing connection, missing original source archive bytes, missing revision/fingerprint, or absent/invalidated approvals all fail closed. The default packaged 2026 bundle does not contain the original 52 MB source ZIP, so it remains disabled and cannot be automatically selected until the original bytes are made available and independently verified. UI workflows and family approval status presentation remain follow-up work.
