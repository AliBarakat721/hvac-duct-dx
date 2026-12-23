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

1. Register the current source identity with `CatalogApprovalLedger.register_source_revision(..., source_bytes=..., dataset=...)`. The ledger hashes the exact non-empty source archive/document bytes and serializes the supplied normalized dataset to compute its fingerprint; callers cannot supply claimed hash strings.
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

The 2026 catalog remains disabled in the normal registry. Creating the ledger tables or registering a source archive does not mark any manufacturer value verified.

After the exact original ZIP bytes and normalized dataset are registered in the application database, families explicitly listed in catalog/review_status.py as owner-reviewed may be returned for preliminary selection only. The runtime overlays verification_status=owner_reviewed, approval_status=PRELIMINARY, and preliminary_selection_eligible=true while keeping automatic_selection_approved=false and family_engine_approved=false. This is not manufacturer verification and does not permit engineering approval.

A family is promoted to manufacturer-verified / engineering-approved selection only after the ledger confirms both supplier verification and independent family engineering approval for the exact current source revision, archive bytes, normalized dataset fingerprint, and intact audit chain. Static flags in packaged JSON cannot authorize selection. Missing source bytes, source drift, absent approvals, or an invalid audit chain fail closed.

## Persistence and integration

The ledger accepts an application-owned writable SQLite connection and creates additive approval/audit tables. Supplier verification and family engineering approval must use distinct stable actor identities; case and surrounding whitespace do not create a distinct identity. The archive SHA-256 and normalized dataset fingerprint are both computed from the exact source bytes and dataset mapping passed at ingestion. It does not open, select, or mutate an application database path implicitly. The application integration must pass the same writable database connection used for catalog governance, rather than writing to a packaged read-only database or creating a second registry.

The runtime integration borrows the existing application-owned writable SQLite connection from `ProjectEquipmentContext.database_connection` (or the equivalent explicit `approval_connection` argument to `run_room_diffuser_selection`). That exact connection is passed to `CatalogApprovalLedger` by `DiffuserSelectionService`, so no second registry/database is created. The ledger uses savepoints and does not change the connection's row factory or commit an outer application transaction; the application retains connection and transaction ownership. The selection engine queries the ledger for the exact catalog, family, source revision, source bytes, and normalized dataset fingerprint before allowing owner-reviewed preliminary use or promoting an operating point to verified/approved state. Missing connection, missing original source archive bytes, missing revision/fingerprint, source drift, or an invalid audit chain fail closed. The default packaged 2026 bundle does not contain the original 52 MB source ZIP. The Qt catalog-approval dialog lets an authorized user select the exact ZIP, verifies its SHA-256 against the manifest, and registers the exact bytes in the existing application database. Supplier verification and independent family approval remain explicit human actions with evidence references; the application does not fabricate those approvals.

## Throw evidence is a separate approval dimension

- SCD1/SCD2 three-part labels are interpreted in the owner-confirmed T150/T100/T50 order. Their discharge-pattern factors remain ranges; the conservative upper bound is used for preliminary coverage only. The throw profile remains owner-reviewed, not manufacturer-verified.
- SCD3 keeps the printed 0.25 m/s and 0.10 m/s terminal velocities and their metre distances. 0.25 m/s is approximately 49.21 fpm; it is never rounded or relabelled as a verified 50-fpm throw.
- Round CCD's conflicting source definition remains not verified. A generic ASHRAE Zone 3 estimate, when allowed, is separately labelled preliminary and is not presented as manufacturer throw.
- Generic square 4-way Kc3 is never inferred for SCD1/SCD2 or SCD3. An explicit supported 4scd / 4-way identity is required.


## Parametric Room Designer geometry

The Room Designer persists independent face width/height, neck width/height, discharge pattern, rotation, and the throw terminal-velocity basis. Square and rectangular SCD symbols are generated from the same parametric primitive builder; rectangular DXF blocks encode face and neck dimensions in their block names so missing block definitions can be reconstructed on reopen.

The current Al-Andalosia operating-point tables publish nominal size labels but do not provide separate verified face and neck dimensions. Until those dimensions are supplied and verified, the nominal catalog size is used only as a schematic footprint, tagged as `nominal_size_proxy`. The Room Designer displays this limitation and keeps the project at PRELIMINARY status; the footprint must not be treated as an approved manufacturer face dimension.
