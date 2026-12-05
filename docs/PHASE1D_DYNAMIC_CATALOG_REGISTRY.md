# Phase 1d — Dynamic Catalog Registry, Canonical Schema and Generic Import Engine

Phase 1d is the layer that makes the catalog system *extensible*. Before it, adding
a manufacturer meant editing the selection engine and hand-writing a loader. After
it, a new manufacturer is a CSV file plus a small adapter, and the selection
engine does not change at all.

```
Source file (CSV / XLSX / SQLite / JSON)
        │
        ▼
 catalog/readers.py          format detection, header normalization, read-only access
        │
        ▼
 catalog/adapters/*          manufacturer adapter: column mapping, unit parsing, validation
        │
        ▼
 catalog/schema.py           canonical schema, coercion, validation, provenance
        │
        ▼
 catalog/import_engine.py    plan → apply (transactional) → history → rollback
        │
        ▼
 catalog/registry.py         catalog registry: id, version, status, prefix, metadata
        │
        ▼
 equipment_selection/registry_repository.py   stable catalog source for the engine
        │
        ▼
 equipment_selection/engine.py                Qt-free selection
        │
        ▼
 Qt UI
```

## A. Centralized catalog registry

`catalog/registry.py` implements `CatalogRegistry`, backed by a pluggable
`RegistryStore` protocol with three implementations: `InMemoryRegistryStore`,
`JsonRegistryStore` and `SqliteRegistryStore`.

A `CatalogEntry` is a frozen dataclass with:

`catalog_id`, `version`, `manufacturer`, `name`, `category`, `adapter_id`,
`table_prefix`, `source_file`, `source_sha256`, `source_document`,
`record_count`, `import_status`, `validation_status`, `enabled`,
`import_timestamp_utc`, `importer_version`, `notes`, `metadata`.

The `key` property is `"{catalog_id}:{version}"`.

Public operations:

| Operation | Method |
| --- | --- |
| Register a catalog | `register(entry, replace_existing=False)` |
| Remove a catalog | `unregister(catalog_id, version=None)` |
| Look up | `get(catalog_id, version=None)`, `find_by_id`, `exists` |
| List / filter | `list(manufacturer=, category=, enabled=, adapter_id=, latest_only=)` |
| Versions | `versions(catalog_id)` |
| Facets | `manufacturers()`, `categories()` |
| Enable / disable | `set_enabled`, `enable`, `disable` |
| Metadata | `update_metadata`, `update_status` |
| Table addressing | `resolve_prefix(catalog_id, version=None)` |
| Persistence | `from_json`, `from_sqlite`, `as_dict` |

Two design decisions are worth calling out because they were bugs first:

1. **`table_prefix` may be the empty string.** The legacy QDMT tables predate the
   registry and are unprefixed. Rejecting `""` made it impossible to register the
   Carrier QDMT catalog. The registry now rejects only `None`.
2. **`disable()` does not change `import_status`.** Enabled/disabled is an
   operational switch; import status is a historical fact. Conflating them loses
   audit information.

Nothing in the registry is hardcoded to Carrier or Miraco. The three legacy
families are registered by `catalog/existing.py::bootstrap_registry()` from data,
not from `if manufacturer == ...` branches.

## B. Canonical schema

`catalog/schema.py` defines 47 canonical fields across nine groups:

| Group | Example fields |
| --- | --- |
| Identity | `equipment_id`, `manufacturer`, `model`, `category`, `series` |
| Capacity | `nominal_capacity_btuh`, `nominal_capacity_kbtu`, `sensible_capacity_btuh`, `total_capacity_btuh` |
| Airflow | `nominal_airflow_cfm`, `nominal_airflow_m3h`, `max_esp_inwg` |
| Electrical | `power_supply`, `voltage_min_v`, `voltage_max_v`, `cooling_current_a`, `heating_current_a`, `cooling_input_w`, `heating_input_w` |
| Refrigerant | `refrigerant_type`, `refrigerant_charge_kg` |
| Dimensions | `indoor_dimensions_mm`, `outdoor_dimensions_mm`, `indoor_weight_kg`, `outdoor_weight_kg` |
| Connections | `liquid_line_in`, `gas_line_in`, `drain_hose_mm`, `max_pipe_length_m`, `max_height_diff_m` |
| Operating conditions | `ambient_min_c`, `ambient_max_c`, `entering_wet_bulb_c` |
| Performance / source | `eer_btu_wh`, `cop_ww`, `sound_level_dba`, `source_document`, `source_page` |

Each field is a `FieldSpec` with a declared `type` (`STRING`, `NUMBER`,
`INTEGER`, `BOOLEAN`, `DIMENSION`), a `unit`, and flags `non_negative` and
`zero_is_invalid`. Units are explicit: `btuh`, `kbtu`, `cfm`, `m3h`, `in.wg`,
`Pa`, `mm`, `inch`, `kg`, `A`, `W`, `dBA`, `°C`.

`INCH_FIELDS` marks the four fields (`liquid_line_in`, `gas_line_in`,
`neck_size_in`, `face_size_in`) where glyph canonicalization is legal. Everywhere
else the text is preserved.

`REQUIRED_FIELDS` is `(equipment_id, manufacturer, model, category,
source_document)`. Everything else is optional. A missing optional field is
recorded in `CanonicalEquipment.missing` and stays `None` — it is **never** filled
with a zero. A zero that means "unknown" is worse than a null that means
"unknown", because the selection engine would treat it as a real value.

Manufacturer-specific columns that the canonical schema does not model are kept in
`CanonicalEquipment.extensions` rather than being discarded, so a vendor's extra
data survives a round-trip.

Validation produces `ValidationIssue` objects with a severity
(`ERROR` / `WARNING` / `INFO`) and a code. Errors block an import; warnings are
recorded and surface in the plan preview. Examples: `sensible_capacity_btuh`
greater than `total_capacity_btuh` is an error; a rooftop capacity outside
60–300 kBtu/h is a warning.

## C. Generic import engine

`catalog/readers.py` handles the four supported formats:

| Format | Extensions | Notes |
| --- | --- | --- |
| CSV | `.csv`, `.tsv`, `.txt` | UTF-8 with BOM first, latin-1 fallback, delimiter sniffing, duplicate/blank header repair |
| XLSX | `.xlsx`, `.xlsm` | `openpyxl` read-only mode, sheet selection |
| SQLite | `.sqlite`, `.sqlite3`, `.db` | opened with `mode=ro` |
| JSON | `.json` | bare list or `rows` / `records` / `data` / `items` / `catalogs` wrapper |

`inspect_source()` returns a `SourceInspection` with the format, SHA-256, byte
size, columns, a sample of rows and the detected header row, so a UI can show a
preview before anything is written.

`catalog/import_engine.py` orchestrates the pipeline:

```python
engine = ImportEngine(connection, registry)
plan = engine.plan(
    source="aurora.csv",
    catalog_id="aurora",
    version="1",
    manufacturer="Aurora",      # hint, not a filter
    category="duct_split",
    mapping=None,               # optional manual column mapping
)
print(plan.preview())           # human-readable diff, nothing written
if plan.can_apply:
    result = engine.apply(plan)             # transactional
    # result.run_id, result.status, result.row_count, result.issues
```

Key behaviors:

- **`plan()` never writes.** It reads, maps, validates, detects duplicates and
  computes a diff. `plan.can_apply` is false when there are blocking issues.
- **`apply()` is one `BEGIN IMMEDIATE` transaction.** Rows are snapshotted first;
  any failure rolls the whole run back. Failed imports cannot leave partial data.
- **Idempotence.** Re-planning an unchanged source yields `plan.unchanged = True`
  and `apply()` returns `STATUS_UNCHANGED` without writing.
- **Dry run.** `apply(plan, dry_run=True)` writes nothing and records
  `STATUS_DRY_RUN`.
- **Duplicate detection** compares `equipment_id` (or `system_model` on legacy
  tables, discovered via `PRAGMA table_info`) against other catalogs, skipping the
  catalog being imported.
- **Version-aware table prefixes** keep version bumps additive.
- **Provenance stamping** happens inside the transaction: `import_status`,
  `import_run_id` and `validation_status` are set per record from the actual
  issues found, so a record marked `valid` really did validate.
- **Manual mapping** overrides adapter defaults; mapping to a column that does not
  exist raises `MappingError` rather than silently producing nulls.
- **Rollback** restores the snapshot by `run_id`.

Storage (`catalog/storage.py`) writes the legacy-shaped tables
(`equipment_model`, `cooling_performance`, `airflow_point`, `sound_level`,
`heating_performance`) with the original 31 columns **plus** six additive canonical
columns (`equipment_id`, `catalog_id`, `catalog_version`, `source_page`,
`verification_status`, `provenance_json`). `ensure_tables()` creates the family for
a new prefix on demand, which is what allows a fourth catalog to exist without a
migration.

## D. Manufacturer adapters

`catalog/adapters/base.py` defines the contract:

```python
class ManufacturerAdapter(ABC):
    adapter_id: str
    manufacturer: str
    categories: tuple[str, ...]
    column_aliases: dict[str, tuple[str, ...]]
    supported_fields: tuple[str, ...]

    def detect(self, columns) -> float: ...          # 0.0 – 1.0 confidence
    def default_mapping(self, columns) -> dict: ...
    def build_record(self, row, context) -> CanonicalEquipment: ...
    def validate(self, record) -> list[ValidationIssue]: ...
    def describe(self) -> dict: ...
```

`AdapterRegistry.discover(columns, manufacturer=None)` scores every adapter and
returns the best candidates. **Manufacturer is a hint, not a filter**: a matching
manufacturer adds `+0.05` to the score, but an adapter is never excluded because
the manufacturer string is unfamiliar. This was a real bug — an unknown
manufacturer previously produced "no adapter recognized these columns" even though
the Carrier adapter scored 0.84.

Shipped adapters:

| Adapter | `adapter_id` | Categories | Notable behavior |
| --- | --- | --- | --- |
| `CarrierAdapter` | `carrier` | duct_split, rooftop | Derives capacity from tons or kBtu (`12000 Btu/h` per ton), parses power supply, canonicalizes inch fields while keeping the original |
| `MiracoAdapter` | `miraco` | duct_split | Understands `MBTU`, warns outside 55–300 MBH |
| `AlAndalosiaAdapter` | `al_andalosia` | diffuser | Neck/face/throw/NC/LWA columns, 348 diffuser points |
| `GenericAdapter` | `generic` | duct_split, rooftop, diffuser, other | Alias table built from `CANONICAL_FIELDS` plus vendor-common headings; `detect()` capped at 0.95 so a real vendor adapter always wins |

The `GenericAdapter` is the escape hatch: any well-formed tabular catalog with
recognizable headings imports without writing code. It never invents values — it
uses `values.setdefault()` only for identity defaults that are genuinely derivable
(equipment id, manufacturer, category) and leaves everything else `None`.

Adding a manufacturer is therefore two steps: write an adapter subclass, and append
it to `default_adapter_registry()` in `catalog/adapters/__init__.py`. The registry
discovers it; the selection engine never learns its name.

## E. Mandatory acceptance test — a fourth catalog

`tests/test_phase1d_fourth_catalog_acceptance.py` proves the whole chain with a
catalog that did not exist before: **Aurora**, a two-row duct-split CSV
(`AU-24K`, `AU-36K`) with no adapter written specifically for it.

The four tests are:

1. **`test_fourth_catalog_full_pipeline`** — register → import → validate → store →
   retrieve → select → verify provenance → verify registry/database consistency.
   The selected result carries `catalog_id="aurora"`, `catalog_version="1"` and the
   source SHA-256.
2. **`test_fourth_catalog_is_selectable_through_the_catalog_list`** — the catalog
   appears in `RegistryCatalogSource.catalog_specs()` alongside "All Catalogs" and
   the legacy families, i.e. the UI can offer it without code changes.
3. **`test_selection_engine_has_no_catalog_layer_dependency`** — asserts the
   source of `equipment_selection/engine.py` contains none of `catalog.registry`,
   `catalog.adapters`, `ImportEngine`, `openpyxl` or `pandas`.
4. **`test_disabled_catalog_is_not_selectable`** — disabling the catalog removes it
   from the selectable set without deleting any data.

## Integration and backward compatibility

`equipment_selection/registry_repository.py` is the only bridge between the two
layers. `RegistryCatalogSource` exposes:

- `catalog_specs()` — labels for a UI dropdown, starting with `"All Catalogs"`.
- `entry_for_label()` / `entry_for_prefix()` / `catalog_id_for_label()`.
- `request_for(catalog_id, version=, **kwargs)` — builds a selection request.
- `repository(connection, catalog_id, version=)` and `engine(...)`.
- `select(connection, catalog_id, **kwargs)` — runs a selection and **annotates
  every result** with `catalog_id`, `catalog_version`, `catalog_sha256`,
  `catalog_name` and `manufacturer` in `result.source`.

Backward compatibility is preserved deliberately:

- The three legacy prefixes (`""`, `miraco_`, `rooftop_`) are unchanged, so every
  existing project file still resolves.
- `equipment_selection` keeps its original public API; the registry layer is
  additive.
- Legacy tables keep their 31 columns; canonical columns are appended, never
  substituted.
- `catalog_data.py`, `catalog_provenance.py`, `catalog_verification.py` and
  `catalog_import_history.py` remain in place and remain tested. Nothing was
  removed before its callers were migrated.
- HAP parsing, the diffuser catalog, project save/load and the engineering
  calculations are untouched.

## Catalog updates never silently invalidate selections

A version bump writes to a new table family (`aurora_` vs `aurora_v2_`) and leaves
the old rows in place. A selection made against version 1 therefore keeps
resolving, and keeps reporting version 1's SHA-256, even after version 2 is
imported. This is asserted by
`tests/test_phase1_integration.py::test_selection_provenance_survives_a_version_bump`.

## Test coverage

| Module | Tests |
| --- | --- |
| `tests/test_catalog_normalization.py` | 11 |
| `tests/test_catalog_schema.py` | 13 |
| `tests/test_catalog_registry.py` | 12 |
| `tests/test_catalog_readers.py` | 11 |
| `tests/test_catalog_adapters.py` | 13 |
| `tests/test_catalog_import_engine.py` | 16 |
| `tests/test_phase1d_fourth_catalog_acceptance.py` | 4 |
| `tests/test_phase1_integration.py` | 9 |
