"""Phase 3: deterministic, explainable candidate ranking."""
from __future__ import annotations

from equipment_selection import (
    CompatibilityStatus,
    EquipmentSelectionResult,
    rank_candidates,
    evaluate_candidate,
    requirement_from_room,
)


def _requirement():
    return requirement_from_room(
        {
            "room_id": "R-1",
            "room_name": "Office",
            "system_id": "SYS-1",
            "total_btu": 24_000,
            "sensible_btu": 18_000,
            "cfm": 800,
        },
        required_esp_inwg=0.15,
        required_esp_source_reference="HAP fixture / SYS-1 ESP table",
        required_esp_source_kind="HAP_IMPORT",
    )


def _result(model, *, capacity, airflow, manufacturer="Carrier", catalog_id="qdmt", sensible=None):
    sensible = sensible if sensible is not None else capacity * 0.75
    meta = {
        "airflow_cfm": airflow,
        "airflow_esp_inwg": 0.15,
        "cooling_esp_inwg": 0.15,
        "airflow_provenance": "verified",
        "max_esp_inwg": 0.3,
        "catalog_id": catalog_id,
        "catalog_version": "1",
        "catalog_name": "QDMT",
        "catalog_sha256": "a" * 64,
    }
    row = (
        True, 0.0, model, 30, capacity, sensible, airflow, "220V/1/50Hz", "in",
        "out", "d", "d", 44, "High", 0, "", catalog_id, 11.0, meta,
    )
    return EquipmentSelectionResult(
        suitable=True, score=0.0, model_id=1, manufacturer=manufacturer,
        model_number=model, capacity=capacity, airflow=airflow, esp=0.15,
        catalog_id=catalog_id, source=meta, legacy_row=row,
    )


def _evaluations():
    requirement = _requirement()
    return [
        evaluate_candidate(requirement, _result("BIG", capacity=32_000, airflow=1_100)),
        evaluate_candidate(requirement, _result("FIT", capacity=25_000, airflow=820)),
        evaluate_candidate(requirement, _result("SMALL", capacity=18_000, airflow=600)),
    ]


def test_ranking_is_deterministic_across_repeated_calls():
    first_acceptable, first_rejected = rank_candidates(_evaluations())
    second_acceptable, second_rejected = rank_candidates(list(reversed(_evaluations())))
    assert [item.model for item in first_acceptable] == [item.model for item in second_acceptable]
    assert [item.model for item in first_rejected] == [item.model for item in second_rejected]


def test_best_fit_ranks_first_and_rejected_are_separate():
    acceptable, rejected = rank_candidates(_evaluations())
    assert acceptable[0].model == "FIT"
    assert {item.model for item in rejected} == {"SMALL"}
    assert all(item.is_acceptable for item in acceptable)
    assert all(not item.is_acceptable for item in rejected)


def test_ties_break_on_capacity_then_airflow_then_identity_not_manufacturer():
    requirement = _requirement()
    a = evaluate_candidate(requirement, _result("A", capacity=26_000, airflow=850, manufacturer="Zeta"))
    b = evaluate_candidate(requirement, _result("B", capacity=26_000, airflow=850, manufacturer="Alpha"))
    acceptable, _ = rank_candidates([b, a])
    # Equal engineering fit: model identity decides, never manufacturer preference.
    assert [item.model for item in acceptable] == ["A", "B"]


def test_ranking_explanation_is_present_and_specific():
    acceptable, _ = rank_candidates(_evaluations())
    best = acceptable[0]
    assert best.ranking_explanation
    assert "capacity fit" in best.ranking_explanation
    assert "airflow fit" in best.ranking_explanation


def test_rejected_candidates_explain_why():
    _, rejected = rank_candidates(_evaluations())
    assert rejected
    for item in rejected:
        assert item.ranking_explanation.startswith("rejected:")
        assert item.rejection_reasons


def test_missing_data_candidate_is_not_ranked_as_acceptable():
    requirement = _requirement()
    result = _result("NODATA", capacity=25_000, airflow=None)
    evaluation = evaluate_candidate(requirement, result)
    acceptable, rejected = rank_candidates([evaluation])
    assert not acceptable
    assert rejected[0].status is CompatibilityStatus.MISSING_CATALOG_DATA
