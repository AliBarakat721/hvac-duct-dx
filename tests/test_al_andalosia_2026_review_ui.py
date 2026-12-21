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



def test_new_rcd_rows_are_visible_and_remain_pending_owner_review():
    rows, metadata = load_review_rows()
    rcd = [row for row in rows if row["family"] == "round_ceiling_diffuser_supply"]
    assert len(rcd) == 90
    assert all(row["owner_review_status"] == "PENDING_OWNER_REVIEW" for row in rcd)
    assert all(row["verification_status"] == "transcribed_pending_review" for row in rcd)
    assert any(row["throw"] == "14-12" for row in rcd)
    assert any(row["pressure"] == ".034" for row in rcd)
    assert any(row["sound"] == "<20" for row in rcd)
    assert metadata["automatic_selection_approved"] is False



def test_round_review_rows_expose_velocity_pressure_and_raw_units():
    rows, _ = load_review_rows()
    rcd = next(row for row in rows if row["family"] == "round_ceiling_diffuser_supply")
    assert rcd["an"] == "0.196"
    assert rcd["ak"] == "0.13"
    assert rcd["neck_velocity"] == "300"
    assert rcd["airflow"] == "60"
    assert rcd["velocity_pressure"] == "0.007"
    assert rcd["pressure"] == "0.025"



def test_round_ccd_rows_match_source_corrections_and_remain_pending():
    rows, metadata = load_review_rows()
    round_rows = [row for row in rows if row["family"] == "round_ccd_supply"]
    assert len(round_rows) == 90
    assert all(row["owner_review_status"] == "PENDING_OWNER_REVIEW" for row in round_rows)
    assert metadata["automatic_selection_approved"] is False
    assert any(row["size"] == "8 in" and row["neck_velocity"] == "1400"
               and row["sound"] == "47" for row in round_rows)
    assert any(row["size"] == "14 in" and row["neck_velocity"] == "1200"
               and row["throw"] == "19-27" for row in round_rows)
    assert any(row["size"] == "18 in" and row["neck_velocity"] == "1200"
               and row["sound"] == "51" for row in round_rows)
    assert any(row["size"] == "24 in" and row["neck_velocity"] == "1000"
               and row["airflow"] == "3130" for row in round_rows)
    assert any(row["velocity_pressure"] == "0.007" for row in round_rows)
