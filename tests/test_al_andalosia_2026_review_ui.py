from catalog.al_andalosia_2026_review import load_review_rows


def test_review_surface_exposes_all_source_records_and_exact_provenance():
    rows, metadata = load_review_rows()

    assert metadata["record_count"] == 630
    assert metadata["catalog_id"] == "al_andalosia_air_outlets_2026"
    assert metadata["automatic_selection_approved"] is False
    assert metadata["source_data_user_reviewed"] is False
    assert metadata["source_data_user_reviewed_record_count"] == 540
    assert metadata["source_data_review_pending_families"] == ["round_ccd_supply"]
    assert sum(row["owner_review_status"] == "OWNER_REVIEWED" for row in rows) == 540
    assert sum(row["owner_review_status"] == "PENDING_OWNER_REVIEW" for row in rows) == 90
    assert metadata["structural_validation_errors"] == []
    assert len(rows) == 630

    supply = next(row for row in rows if row["table"] == "SCD1_SCD2_SUPPLY")
    assert supply["pdf"]
    assert supply["pdf_page"] >= 1
    assert supply["row"]
    assert supply["throw"]
    assert supply["sound"] == "<15"
    assert supply["owner_review_status"] == "OWNER_REVIEWED"
    assert supply["verification_status"] == (
        "visually_transcribed_pending_supplier_confirmation"
    )


def test_review_rows_preserve_source_anomalies_without_silent_correction():
    rows, _ = load_review_rows()

    assert any(row["throw"] == "31-38--54" for row in rows)
    assert any(row["throw"] == "14-12-35" for row in rows)
    assert any(row["ak"] == "b" for row in rows)



def test_round_ccd_rows_match_source_corrections_and_remain_pending():
    rows, metadata = load_review_rows()
    round_rows = [row for row in rows if row["family"] == "round_ccd_supply"]
    assert len(round_rows) == 90
    assert all(row["owner_review_status"] == "PENDING_OWNER_REVIEW" for row in round_rows)
    assert metadata["automatic_selection_approved"] is False
    assert len(metadata["source_definition_warnings"]) == 2
    assert any("700 -600" in note and "1600-1100" in note for note in metadata["source_definition_warnings"])
    assert any("200 FPM" in note and "50 FPM" in note for note in metadata["source_definition_warnings"])
    assert any(row["size"] == "8 in" and row["neck_velocity"] == "1400"
               and row["sound"] == "47" for row in round_rows)
    assert any(row["size"] == "14 in" and row["neck_velocity"] == "1200"
               and row["throw"] == "19-27" for row in round_rows)
    assert any(row["size"] == "18 in" and row["neck_velocity"] == "1200"
               and row["sound"] == "51" for row in round_rows)
    assert any(row["size"] == "24 in" and row["neck_velocity"] == "1000"
               and row["airflow"] == "3130" for row in round_rows)
    assert any(row["velocity_pressure"] == "0.007" for row in round_rows)
    assert all(row["pdf"] == "02  ROUND CEILLING DIFFUSER.pdf" for row in round_rows)
    flagged = next(row for row in round_rows if row["size"] == "12 in" and row["neck_velocity"] == "300")
    assert "235.5" in flagged["notes"]


def test_engineering_diagnostics_are_visible_but_separate_from_source_values():
    rows, metadata = load_review_rows()
    row = next(row for row in rows if row["family"] == "square_scd1_scd2_supply"
               and row["size"] == "21 x 21" and row["neck_velocity"] == "600")
    assert row["pressure"] == "0.036"
    assert "0.137" in row["engineering_diagnostics"]
    assert "HIGH (95%)" in row["engineering_diagnostics"]
    assert metadata["automatic_selection_approved"] is False


def test_diffuser_workspace_review_action_opens_read_only_catalog_dialog(monkeypatch):
    import ui_shell
    import catalog.al_andalosia_2026_review as review_module

    calls = []

    class Dialog:
        def exec(self):
            calls.append("exec")

    parent = object()
    monkeypatch.setattr(
        review_module, "create_review_dialog",
        lambda received_parent: (calls.append(received_parent) or Dialog()),
    )

    ui_shell._open_al_andalosia_2026_review(parent)

    assert calls == [parent, "exec"]


def test_catalog_review_explains_supplier_and_family_approval_release_gates():
    _, metadata = load_review_rows()

    workflow = metadata["approval_workflow"]
    assert len(workflow) == 4
    assert "controlled PDF revision" in workflow[0]
    assert "written manufacturer confirmation" in workflow[1]
    assert "responsible approver" in workflow[2]
    assert "keep the catalog disabled" in workflow[3]
