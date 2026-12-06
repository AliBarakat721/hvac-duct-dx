from duct_design.cad import (
    AssignmentSource,
    AssignmentStatus,
    CadDiffuserAssignment,
    RoomMatchStatus,
    geometry_signature,
    match_cad_rooms,
    merge_cad_assignments,
)


def _assignment(handle="H1", *, source=AssignmentSource.AUTOMATIC, signature="sig-1"):
    return CadDiffuserAssignment(
        diffuser_id=f"D-{handle}", entity_handle=handle, equipment_id="AHU-1",
        room_id="G01", airflow_cfm=400, position=(10.0, 20.0, 0.0),
        orientation_deg=90.0, neck_size="12 in", assignment_source=source,
        geometry_signature=signature,
    )


def test_cad_diffuser_contract_contains_all_engineering_link_fields():
    assignment = _assignment(source=AssignmentSource.MANUAL)

    assert assignment.validate() == ()
    payload = assignment.to_dict()
    assert payload["diffuser_id"] == "D-H1"
    assert payload["equipment_id"] == "AHU-1"
    assert payload["room_id"] == "G01"
    assert payload["airflow_cfm"] == 400
    assert payload["position"] == [10.0, 20.0, 0.0]
    assert payload["assignment_source"] == "manual"


def test_room_matching_is_exact_then_normalized_and_never_guesses_ambiguous_rooms():
    matches = match_cad_rooms(
        [{"room_id": "G01"}, {"room_id": "g-02"}, {"room_id": "Office"}, {"room_id": "UNKNOWN"}],
        [
            {"room_id": "G01", "room_name": "Office"},
            {"room_id": "G02", "room_name": "Conference"},
            {"room_id": "OFFICE-A", "room_name": "Office"},
        ],
    )

    by_id = {item.cad_room_id: item for item in matches}
    assert by_id["G01"].status is RoomMatchStatus.EXACT
    assert by_id["g-02"].status is RoomMatchStatus.NORMALIZED
    assert by_id["Office"].status is RoomMatchStatus.AMBIGUOUS
    assert by_id["Office"].engineering_room_id is None
    assert by_id["UNKNOWN"].status is RoomMatchStatus.UNMATCHED


def test_manual_room_match_overrides_automatic_identity_only_when_target_exists():
    matches = match_cad_rooms(
        [{"room_id": "CAD-1"}, {"room_id": "CAD-2"}],
        [{"room_id": "ENG-1"}],
        manual_matches={"CAD-1": "ENG-1", "CAD-2": "DELETED"},
    )

    assert matches[0].status is RoomMatchStatus.MANUAL
    assert matches[0].engineering_room_id == "ENG-1"
    assert matches[1].status is RoomMatchStatus.UNMATCHED
    assert matches[1].confidence == 0


def test_merge_preserves_manual_assignment_when_automatic_scan_changes():
    manual = _assignment(source=AssignmentSource.MANUAL)
    fresh = _assignment(signature="new-signature")
    auto_new = _assignment("H2")

    auto, retained_manual, diagnostics = merge_cad_assignments(
        [manual], [fresh, auto_new], {"H1": "new-signature", "H2": "sig-2"},
    )

    assert {row.entity_handle for row in retained_manual} == {"H1"}
    assert retained_manual[0].assignment_status is AssignmentStatus.REVIEW_GEOMETRY_CHANGED
    assert {row.entity_handle for row in auto} == {"H2"}
    assert diagnostics


def test_missing_manual_assignment_is_kept_unresolved_and_not_retargeted():
    manual = _assignment(source=AssignmentSource.MANUAL)
    replacement = _assignment("H2")

    auto, retained_manual, diagnostics = merge_cad_assignments(
        [manual], [replacement], {"H2": "sig-2"},
    )

    assert auto[0].entity_handle == "H2"
    assert retained_manual[0].entity_handle == "H1"
    assert retained_manual[0].assignment_status is AssignmentStatus.UNRESOLVED_MISSING_ENTITY
    assert "missing entity H1" in diagnostics[0]


def test_geometry_signature_is_stable_and_changes_with_source_geometry():
    first = {"handle": "H1", "kind": "CIRCLE", "layer": "DIFF", "geometry": [[1, 2, 0]], "closed": False}
    second = dict(first, geometry=[[2, 2, 0]])

    assert geometry_signature(first) == geometry_signature(first)
    assert geometry_signature(first) != geometry_signature(second)


def test_invalid_assignment_reports_actionable_validation_errors():
    invalid = CadDiffuserAssignment(
        diffuser_id="", entity_handle="", equipment_id=None, room_id=None,
        airflow_cfm=-1, position=(float("nan"), 0.0), orientation_deg=float("inf"),
    )

    errors = invalid.validate()
    assert "diffuser_id and entity_handle are required" in errors
    assert "position must contain finite coordinates" in errors
    assert "airflow_cfm must be finite and non-negative" in errors
    assert "orientation_deg must be finite" in errors
