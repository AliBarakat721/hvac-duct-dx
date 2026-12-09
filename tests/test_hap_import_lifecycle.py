from integration import ProjectRoomService, RoomCandidate
from integration.hap_import_lifecycle import reconcile_hap_import, source_identity


SQUARE = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))


def _room(room_id="HAP-1", name="Office", load=1000.0):
    return {
        "room_id": room_id,
        "room_name": name,
        "system_id": "SYS-1",
        "zone_id": "ZONE-1",
        "loads": {"total_cooling_w": {"value": load, "unit": "W"}},
        "airflow": {"supply_m3_s": {"value": 0.5, "unit": "m³/s"}},
        "extraction_metadata": {
            "hap_space_id": room_id,
            "hap_source_identity": "SYS-1:zone-1:space-office",
        },
    }


def _service_with_approved_room():
    service = ProjectRoomService()
    room = service.accept(
        "SYS-1", [RoomCandidate("cad-1", "Office", SQUARE, source_drawing="plan.dxf")]
    ).accepted[0]
    service.update_relationship(
        room.room_id,
        source_mappings={"hap": {"source_id": "HAP-1", "status": "confirmed"}},
        engineering={"validation_status": "passed", "geometry_revision": 0},
    )
    service.approve(room.room_id, actor="reviewer", reason="Initial HAP review")
    assert service.is_ready_for_calculation(room.room_id)
    return service, room


def test_changed_hap_revision_invalidates_approval_and_downstream_results():
    service, room = _service_with_approved_room()
    event = reconcile_hap_import(
        service,
        {"rooms": [_room(load=1000.0)]},
        {"rooms": [_room(load=1600.0)]},
        filename="report.RTF", sha256_digest="b" * 64, import_revision=2,
    )
    relation = service.relationship(room.room_id)
    assert event["modified_room_ids"] == ["HAP-1"]
    assert {item["type"] for item in event["conflicts"]} >= {
        "MODIFIED_ROOM", "STALE_MAPPING"
    }
    assert relation["approval"]["state"] == "STALE"
    assert relation["downstream_results"]["status"] == "STALE"
    assert relation["source_revision"]["import_revision"] == 2
    assert not service.is_ready_for_calculation(room.room_id)


def test_rename_and_removal_are_reported_and_invalidate_mapping():
    service, room = _service_with_approved_room()
    renamed = reconcile_hap_import(
        service,
        {"rooms": [_room()]},
        {"rooms": [_room(name="Conference Room")]},
        filename="report.RTF", sha256_digest="c" * 64, import_revision=2,
    )
    assert renamed["renamed_room_ids"] == ["HAP-1"]
    assert service.relationship(room.room_id)["approval"]["state"] == "STALE"

    service, room = _service_with_approved_room()
    renamed = reconcile_hap_import(
        service,
        {"rooms": [_room()]},
        {"rooms": [_room(room_id="HAP-2", name="Conference Room")]},
        filename="report.RTF", sha256_digest="e" * 64, import_revision=2,
    )
    assert renamed["rename_pairs"] == [["HAP-1", "HAP-2"]]
    assert renamed["added_room_ids"] == []
    assert renamed["removed_room_ids"] == []
    assert service.relationship(room.room_id)["approval"]["state"] == "STALE"
    assert {item["type"] for item in renamed["conflicts"]} >= {
        "RENAMED_ROOM", "STALE_MAPPING"
    }

    service, room = _service_with_approved_room()
    removed = reconcile_hap_import(
        service,
        {"rooms": [_room()]}, {"rooms": []},
        filename="report.RTF", sha256_digest="d" * 64, import_revision=2,
    )
    assert removed["removed_room_ids"] == ["HAP-1"]
    assert "removed" in service.relationship(room.room_id)["stale_reasons"][-1]
    assert {item["type"] for item in removed["conflicts"]} >= {
        "REMOVED_ROOM", "ORPHANED_MAPPING"
    }


def test_duplicate_source_identity_is_classified_without_dropping_records():
    current = {
        "contract": "room-engineering/v1",
        "rooms": [_room("HAP-1", load=1000.0), _room("HAP-2", load=1500.0)],
    }
    event = reconcile_hap_import(
        ProjectRoomService(), None, current,
        filename="report.RTF", sha256_digest="f" * 64, import_revision=1,
    )
    duplicates = [item for item in event["conflicts"]
                  if item["type"] == "DUPLICATE_SOURCE_ID"]
    assert len(duplicates) == 1
    assert duplicates[0]["room_ids"] == ["HAP-1", "HAP-2"]
    assert event["added_room_ids"] == ["HAP-1", "HAP-2"]


def test_new_duplicate_source_record_invalidates_existing_approval():
    service, room = _service_with_approved_room()
    original = _room("HAP-1", load=1000.0)
    duplicate = _room("HAP-2", load=1400.0)
    event = reconcile_hap_import(
        service,
        {"rooms": [original]},
        {"rooms": [original, duplicate]},
        filename="report.RTF", sha256_digest="9" * 64, import_revision=2,
    )
    assert any(item["type"] == "DUPLICATE_SOURCE_ID"
               for item in event["conflicts"])
    assert room.room_id in event["invalidated_canonical_room_ids"]
    assert service.relationship(room.room_id)["approval"]["state"] == "STALE"
    assert not service.is_ready_for_calculation(room.room_id)


def test_source_identity_distinguishes_same_filename_content(tmp_path):
    first = tmp_path / "same.RTF"
    first.write_text("revision A", encoding="utf-8")
    name_a, digest_a = source_identity(first, "ignored")
    first.write_text("revision B", encoding="utf-8")
    name_b, digest_b = source_identity(first, "ignored")
    assert name_a == name_b == "same.RTF"
    assert digest_a != digest_b


def test_reconcile_hap_import_rolls_back_on_partial_failure(monkeypatch):
    import pytest

    service = ProjectRoomService()
    rooms = service.accept(
        "SYS-1",
        [
            RoomCandidate(
                "cad-1",
                "Office A",
                SQUARE,
                source_drawing="plan.dxf",
                source_identifiers={"handle": "H1"},
            ),
            RoomCandidate(
                "cad-2",
                "Office B",
                SQUARE,
                source_drawing="plan.dxf",
                source_identifiers={"handle": "H2"},
            ),
        ],
    ).accepted
    for idx, room in enumerate(rooms, start=1):
        service.update_relationship(
            room.room_id,
            source_mappings={"hap": {"source_id": f"HAP-{idx}", "status": "confirmed"}},
            engineering={"validation_status": "passed", "geometry_revision": 0},
        )
        service.approve(room.room_id, actor="reviewer", reason="Approved")

    before_snap = service.create_snapshot()
    orig_invalidate = service.invalidate_source_dependency
    calls = 0

    def fail_on_second(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("injected lifecycle failure")
        return orig_invalidate(*args, **kwargs)

    monkeypatch.setattr(service, "invalidate_source_dependency", fail_on_second)

    with pytest.raises(RuntimeError, match="injected lifecycle failure"):
        reconcile_hap_import(
            service,
            {"rooms": [_room("HAP-1", load=1000.0), _room("HAP-2", load=1200.0)]},
            {"rooms": [_room("HAP-1", load=1500.0), _room("HAP-2", load=1700.0)]},
            filename="report.RTF",
            sha256_digest="a" * 64,
            import_revision=2,
        )

    assert service._rooms == before_snap.rooms
    assert service._fingerprints == before_snap.fingerprints
    assert service._relationships == before_snap.relationships
    assert all(service.is_ready_for_calculation(room.room_id) for room in rooms)
