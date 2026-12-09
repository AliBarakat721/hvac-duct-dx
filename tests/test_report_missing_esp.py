from docx import Document

from main import DB
from report_builder import (
    generate_detailed_report,
    load_model_data,
    render_system_block,
)


def test_missing_esp_does_not_select_an_assumed_performance_point(tmp_path):
    conditions = {"fan_speed": "High", "outdoor_db": 43}

    data = load_model_data(DB, "53QDMT12-718", conditions)

    assert data is not None
    assert data["perf"] is None
    assert data["sound"] is None
    assert data["heat"] is None

    output = tmp_path / "report.docx"
    success, message = generate_detailed_report(
        DB, "53QDMT12-718", conditions, output
    )

    assert success, message
    document = Document(output)
    text = "\n".join(
        [paragraph.text for paragraph in document.paragraphs]
        + [
            cell.text
            for table in document.tables
            for row in table.rows
            for cell in row.cells
        ]
    )
    assert "Not provided" in text
    assert "0.200 in.wg" not in text
    assert "Not available for these conditions" in text


def test_system_report_block_displays_unknown_esp_without_catalog_lookup():
    conditions = {"fan_speed": "High", "outdoor_db": 43}
    data = load_model_data(DB, "53QDMT12-718", conditions)
    document = Document()

    render_system_block(document, "System 1", data, conditions)

    text = "\n".join(
        [paragraph.text for paragraph in document.paragraphs]
        + [
            cell.text
            for table in document.tables
            for row in table.rows
            for cell in row.cells
        ]
    )
    assert "Not provided" in text
    assert "0.200 in.wg" not in text
    assert "Not available for these conditions" in text
    assert "Required ESP Source" in text
    assert "Source not captured" in text


def test_system_report_labels_required_source_and_available_catalog_point():
    conditions = {
        "esp": 0.25,
        "required_esp_inwg": 0.25,
        "esp_source_reference": "G01.RTF#SYS-1 fan schedule",
        "esp_source_kind": "HAP_IMPORT",
        "required_esp_provenance": {
            "status": "SOURCE_RECORDED",
            "value_inwg": 0.25,
            "source_reference": "G01.RTF#SYS-1 fan schedule",
            "source_kind": "HAP_IMPORT",
        },
        "airflow_esp_inwg": 0.20,
        "available_esp_provenance": {
            "status": "VERIFIED_CATALOG_OPERATING_POINT",
        },
    }
    data = load_model_data(DB, "53QDMT12-718", {"fan_speed": "High"})
    document = Document()

    render_system_block(document, "System 1", data, conditions)

    text = "\n".join(
        [paragraph.text for paragraph in document.paragraphs]
        + [
            cell.text
            for table in document.tables
            for row in table.rows
            for cell in row.cells
        ]
    )
    assert "0.250 in.wg" in text
    assert "G01.RTF#SYS-1 fan schedule" in text
    assert "HAP_IMPORT / SOURCE_RECORDED" in text
    assert "0.200 in.wg" in text
    assert "VERIFIED_CATALOG_OPERATING_POINT" in text
