"""Manufacturer adapter tests: discovery, mapping, record construction."""
from __future__ import annotations


from catalog.adapters import (
    AlAndalosiaAdapter,
    CarrierAdapter,
    GenericAdapter,
    MiracoAdapter,
    default_adapter_registry,
)
from catalog.adapters.base import AdapterContext, derive_equipment_id
from catalog.schema import CanonicalEquipment, validate_record


def _context(**overrides):
    payload = {
        "catalog_id": "test",
        "catalog_name": "Test Catalog",
        "catalog_version": "1",
        "source_document": "test.xlsx",
        "default_manufacturer": "Test",
        "default_category": "duct_split",
    }
    payload.update(overrides)
    return AdapterContext(**payload)


def test_default_registry_exposes_every_builtin_adapter():
    registry = default_adapter_registry()
    assert {adapter.adapter_id for adapter in registry.all()} == {
        "al_andalosia", "carrier", "generic", "miraco",
    }


def test_carrier_adapter_wins_on_a_carrier_style_export():
    registry = default_adapter_registry()
    columns = [
        "System Model", "Nominal Class kBTU", "Rated Cooling BTUH",
        "Rated Heating BTUH", "Nominal Airflow CFM", "Power Supply",
        "Pipe Liquid Inch", "Pipe Gas Inch", "Indoor Sound dBA",
    ]
    adapter, score = registry.discover(columns)
    assert adapter.adapter_id == "carrier"
    assert score > 0.4


def test_miraco_adapter_wins_on_mbtu_headings():
    registry = default_adapter_registry()
    columns = ["System Model", "MBTU", "Rated Cooling BTUH", "Nominal Airflow CFM"]
    adapter, _ = registry.discover(columns, manufacturer="Miraco")
    assert adapter.adapter_id == "miraco"


def test_al_andalosia_adapter_wins_on_diffuser_headings():
    registry = default_adapter_registry()
    columns = ["Neck Size", "Face Size", "Airflow CFM", "Throw FT", "NC Level"]
    adapter, _ = registry.discover(columns)
    assert adapter.adapter_id == "al_andalosia"


def test_unknown_manufacturer_does_not_eliminate_every_candidate():
    """A new brand must still be importable before anyone writes an adapter."""
    registry = default_adapter_registry()
    columns = ["Model", "Rated Cooling BTUH", "Airflow CFM"]
    adapter, score = registry.discover(columns, manufacturer="Brand New Co")
    assert adapter is not None
    assert score >= 0.2


def test_manufacturer_hint_breaks_ties_toward_the_named_vendor():
    registry = default_adapter_registry()
    columns = ["Model", "MBTU", "Rated Cooling BTUH", "Nominal Airflow CFM"]
    hinted, _ = registry.discover(columns, manufacturer="Miraco")
    assert hinted.adapter_id == "miraco"


def test_generic_adapter_builds_a_complete_canonical_record():
    adapter = GenericAdapter()
    row = {
        "Model": "AU-24K",
        "Category": "duct_split",
        "Nominal Class kBTU": "24",
        "Rated Cooling BTUH": "24,000",
        "Sensible Capacity BTUH": "16800",
        "Airflow CFM": "800",
        "ESP inwg": "0.30",
        "Sound dBA": "45.5",
        "Power Supply": "220-240/1/50",
        "Refrigerant": "R410A",
        "Liquid Line": '3/8"',
        "Gas Line": '5/8"',
        "Dimensions mm": "1000 x 250 x 700 mm",
        "Weight kg": "32",
        "EER": "11.5",
    }
    mapping = adapter.default_mapping(row.keys())
    record = adapter.build_record(row, mapping, _context(), row_number=2)
    assert isinstance(record, CanonicalEquipment)
    assert record.values["equipment_id"] == "test:AU-24K"
    assert record.values["total_capacity_btuh"] == 24000.0
    assert record.values["liquid_line_in"] == "3/8"
    assert record.values["phase"] == 1
    assert record.values["frequency_hz"] == 50.0
    assert validate_record(record) == []


def test_generic_adapter_preserves_the_printed_inch_value():
    adapter = GenericAdapter()
    row = {"Model": "X", "Liquid Line": "3/8\u201d", "Gas Line": "5/8\u201d"}
    mapping = adapter.default_mapping(row.keys())
    record = adapter.build_record(row, mapping, _context(), row_number=1)
    assert record.values["liquid_line_in"] == "3/8"
    assert record.original["liquid_line_in"] == "3/8\u201d"


def test_generic_adapter_never_invents_missing_values():
    adapter = GenericAdapter()
    row = {"Model": "X"}
    mapping = adapter.default_mapping(row.keys())
    record = adapter.build_record(row, mapping, _context(), row_number=1)
    assert "airflow_cfm" not in record.values
    assert "total_capacity_btuh" not in record.values


def test_carrier_adapter_converts_tons_to_btuh():
    adapter = CarrierAdapter()
    row = {"Model": "50TJ-012", "Tons": "10"}
    mapping = adapter.default_mapping(row.keys())
    record = adapter.build_record(row, mapping, _context(default_category="rooftop"),
                                  row_number=1)
    assert record.values["nominal_capacity_btuh"] == 120000.0
    assert record.values["nominal_capacity_kbtu"] == 120.0


def test_al_andalosia_adapter_reads_the_legacy_diffuser_table():
    adapter = AlAndalosiaAdapter()
    rows = adapter.catalog_rows()
    assert len(rows) == 348
    assert {"neck_size", "airflow_cfm"} <= set(rows[0])


def test_al_andalosia_adapter_preserves_raw_side_flow_anomaly_in_canonical_record():
    adapter = AlAndalosiaAdapter()
    row = next(
        item for item in adapter.catalog_rows()
        if item["model"] == "4SCD-15" and item["neck_velocity_fpm"] == 500
    )

    assert row["airflow_cfm"] == 780
    assert row["directional_flow_cfm_each"] == 159
    assert row["directional_flow_cfm_each_expected"] == 195
    assert row["directional_flow_balance_ok"] is False

    mapping = adapter.default_mapping(row.keys())
    record = adapter.build_record(
        row, mapping, _context(default_category="diffuser"), row_number=1
    )
    assert record.extensions["al_andalosia:directional_flow_cfm_each"] == 159
    assert record.extensions["al_andalosia:directional_flow_cfm_each_expected"] == 195
    assert record.extensions["al_andalosia:directional_flow_balance_ok"] is False
    issues = adapter.validate(record)
    assert any(
        issue.field == "directional_flow_cfm_each"
        and issue.severity.value == "warning"
        for issue in issues
    )


def test_derive_equipment_id_is_catalog_scoped_and_stable():
    assert derive_equipment_id("aurora", "AU-24K", 3) == "aurora:AU-24K"
    assert derive_equipment_id("aurora", None, 3) == "aurora:row-3"


def test_every_adapter_describes_itself_for_the_registry():
    for adapter in (CarrierAdapter(), MiracoAdapter(), AlAndalosiaAdapter(),
                    GenericAdapter()):
        described = adapter.describe()
        assert described["adapter_id"] == adapter.adapter_id
        assert described["supported_fields"]


def test_canonical_headings_from_a_new_manufacturer_fall_back_to_generic():
    """A brand-new vendor must never be captured by another vendor's adapter.

    Canonical headings overlap every adapter's alias list, so a short vendor
    list can outscore ``generic`` on a file it has never seen. Discovery must
    treat headings that are shared between vendors as *no* evidence for any of
    them, and only hand a file to a vendor adapter when that adapter recognises
    vocabulary the generic adapter does not know.
    """
    registry = default_adapter_registry()
    canonical = [
        "Equipment ID", "Manufacturer", "Model", "Category",
        "Nominal Capacity BTUH", "Nominal Capacity kBTU", "Nominal Airflow CFM",
        "Nominal Airflow m3/h", "Indoor Sound dBA", "Power Supply",
        "Liquid Line In", "Gas Line In", "Source Document",
    ]
    adapter, _ = registry.discover(canonical, manufacturer="Aurora")
    assert adapter.adapter_id == "generic"

    # Vendor-specific headings still select the vendor adapter.
    carrier_columns = ["System Model", "Nominal Class kBTU", "Rated Cooling BTUH",
                       "Rated Heating BTUH", "Nominal Airflow CFM", "Power Supply"]
    adapter, _ = registry.discover(carrier_columns, manufacturer="Carrier")
    assert adapter.adapter_id == "carrier"

    adapter, _ = registry.discover(["System Model", "MBTU", "Rated Cooling BTUH"],
                                   manufacturer="Miraco")
    assert adapter.adapter_id == "miraco"

    # Headings that match nothing at all must not invent an adapter.
    assert registry.discover(["alpha", "beta", "gamma"]) is None


def test_discovery_is_scale_invariant_across_adapter_breadth():
    """Coverage is measured against the file, not the adapter's alias count.

    The generic adapter owns far more aliases than any vendor adapter. Scoring
    by "fraction of my aliases present" would therefore always favour the
    narrow adapter; scoring by "fraction of the file I understand" does not.
    """
    registry = default_adapter_registry()
    canonical = [
        "Equipment ID", "Manufacturer", "Model", "Category",
        "Nominal Capacity BTUH", "Nominal Capacity kBTU", "Nominal Airflow CFM",
        "Nominal Airflow m3/h", "Indoor Sound dBA", "Power Supply",
        "Liquid Line In", "Gas Line In", "Source Document",
    ]
    generic = registry.get("generic")
    carrier = registry.get("carrier")
    assert generic.detect(canonical) > carrier.detect(canonical)


def test_al_andalosia_adapter_rejects_non_finite_imported_performance_values():
    adapter = AlAndalosiaAdapter()
    row = {
        "Model": "CCD-10", "Category": "diffuser",
        "Airflow CFM": "nan", "Neck Velocity FPM": "900",
        "Pressure Drop inwg": "0.12", "Source SHA256": "a" * 64,
    }
    mapping = adapter.default_mapping(row.keys())
    record = adapter.build_record(
        row, mapping, _context(default_category="diffuser"), row_number=2)
    issues = adapter.validate(record)
    assert any(issue.field == "airflow_cfm" for issue in issues)


def test_al_andalosia_adapter_rejects_malformed_source_hash():
    adapter = AlAndalosiaAdapter()
    row = {
        "Model": "CCD-10", "Category": "diffuser",
        "Airflow CFM": "400", "Source SHA256": "not-a-sha256",
    }
    mapping = adapter.default_mapping(row.keys())
    record = adapter.build_record(
        row, mapping, _context(default_category="diffuser"), row_number=2)
    issues = adapter.validate(record)
    assert any(issue.field == "source_sha256" for issue in issues)
