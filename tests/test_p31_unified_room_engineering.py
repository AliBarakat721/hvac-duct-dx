import pytest

from integration import ProjectRoomService, RoomCandidate
from room_engineering import RoomEngineering, match_rooms, normalize_name
from room_engineering.matching import MatchStatus, is_valid_english_name
from equipment_selection.room_adapter import room_engineering_to_input


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def make_candidate(name="Office"):
    return RoomCandidate(
        candidate_id="cad-1", name=name, exterior_polygon_m=SQUARE,
        source_drawing="plan.dxf", source_identifiers={"handle": "H1"},
    )


def test_english_names_are_accepted_and_normalized_consistently():
    assert is_valid_english_name("North Wing - Office 2")
    assert normalize_name(" North Wing—Office   2 ") == "north wing office 2"
    assert normalize_name("Office") == normalize_name(" office ")


def test_non_english_import_name_is_rejected_without_source_rewrite():
    imported_name = chr(0x0627) + chr(0x0644) + chr(0x0645) + chr(0x0643) + chr(0x062A) + chr(0x0628)
    service = ProjectRoomService()
    result = service.accept("SYS-1", [make_candidate(imported_name)])
    assert not result.accepted
    assert "INVALID_NAME" in result.errors[0].message
    assert result.errors[0].candidate_id == "cad-1"
    assert normalize_name(imported_name) == ""


def test_invalid_hap_name_is_not_matched_or_allowed_into_equipment_calculation():
    imported_name = "Room " + chr(0x0627)
    imported = RoomEngineering(room_id="hap-1", room_name=imported_name)
    application = RoomEngineering(room_id="app-1", room_name="Room")
    matched = match_rooms([imported], [application])
    assert matched[0].status is MatchStatus.INVALID_NAME
    with pytest.raises(ValueError, match="INVALID_NAME"):
        room_engineering_to_input(imported)


def test_explicit_english_replacement_preserves_exact_original_name():
    imported_name = "Imported " + chr(0x0627) + " Value"
    imported = RoomEngineering(
        room_id="hap-1", room_name=imported_name,
        extraction_metadata={"original_room_name": imported_name},
    )
    replaced = imported.renamed("Conference Room")
    assert replaced.room_name == "Conference Room"
    assert replaced.extraction_metadata["name_provenance"]["original_imported_name"] == imported_name
    assert room_engineering_to_input(replaced).room_name == "Conference Room"


def test_empty_name_never_matches_and_ambiguous_english_match_stays_ambiguous():
    empty = RoomEngineering(room_id="hap-empty", room_name="---")
    result = match_rooms([empty], [RoomEngineering(room_id="app", room_name="")])
    assert result[0].status is MatchStatus.INVALID_NAME

    imported = RoomEngineering(room_id="hap-1", room_name="Main Office")
    apps = [RoomEngineering(room_id="a", room_name="main-office"),
            RoomEngineering(room_id="b", room_name="Main Office")]
    assert match_rooms([imported], apps)[0].status is MatchStatus.AMBIGUOUS


def test_registry_round_trip_preserves_room_identity_and_relationships():
    service = ProjectRoomService()
    room = service.accept("SYS-1", [make_candidate()]).accepted[0]
    service.update_relationship(
        room.room_id,
        source_mappings={"hap": {"source_id": "HAP-SPACE-1", "status": "confirmed"}},
        engineering={"validation_status": "passed", "total_cooling_w": 2500.0},
        provenance=[{"source": "HAP", "raw_value": 2500, "raw_unit": "W"}],
    )
    payload = service.to_dict()
    restored = ProjectRoomService()
    restored.restore_dict(payload, project_key="project-a")
    again = restored.get("SYS-1", room.room_id)
    assert again is not None
    assert again.room_id == room.room_id
    assert restored.relationship(room.room_id)["source_mappings"]["hap"]["status"] == "confirmed"
    assert restored.relationship(room.room_id)["provenance"][0]["raw_unit"] == "W"


def test_approval_gate_is_audited_and_geometry_change_makes_room_stale():
    service = ProjectRoomService()
    room = service.accept("SYS-1", [make_candidate()]).accepted[0]
    with pytest.raises(ValueError, match="not approved"):
        service.require_ready_for_calculation(room.room_id)
    service.update_relationship(
        room.room_id,
        source_mappings={"hap": {"source_id": "HAP-1", "status": "confirmed"}},
        engineering={"validation_status": "passed", "total_cooling_w": 2500.0},
    )
    approval = service.approve(room.room_id, actor="reviewer", reason="Loads checked")
    assert approval["state"] == "APPROVED"
    assert service.is_ready_for_calculation(room.room_id)
    service.update_geometry("SYS-1", room.room_id,
                            ((0, 0), (5, 0), (5, 4), (0, 4)))
    assert not service.is_ready_for_calculation(room.room_id)
    assert service.relationship(room.room_id)["approval"]["state"] == "STALE"


def test_identical_geometry_does_not_increment_revision():
    service = ProjectRoomService()
    room = service.accept("SYS-1", [make_candidate()]).accepted[0]
    same = service.update_geometry("SYS-1", room.room_id, SQUARE)
    assert same is room
    assert same.geometry_revision == 0
