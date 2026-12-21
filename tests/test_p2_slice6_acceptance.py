"""P2 Slice 6 end-to-end acceptance coverage.

These tests intentionally exercise the production CAD adapter, relationship
registry, project persistence boundary, validator, App project lifecycle, and
read-only diagnostics panel together.  External CAD parsing is represented by
an explicit CadImport fixture, which is the adapter's declared input boundary.
"""

import json

import pytest

from duct_design.cad.models import (
    CadEntity,
    CadEntityKind,
    CadImport,
    CadNetworkMapping,
    CadTerminalMapping,
    EngineeringCategory,
    LayerMapping,
)
from integration.cad_relationship_adapters import (
    CadDrawingIdentity,
    CadRelationshipImport,
    CadTerminalPlacement,
    import_cad_relationships,
)
from integration.project_relationships import (
    AirTerminalKind,
    RelationshipStatus,
    RelationshipType,
)
from integration.project_room_service import ProjectRoomService, RoomCandidate
from integration.referential_integrity import CadDrawingContext, validate_project_relationships
from project_persistence import (
    ProjectFileError,
    create_project_document,
    load_project,
    restore_project_relationships,
    save_project,
)


SQUARE_A = ((0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0))
SQUARE_B = ((6.0, 0.0), (10.0, 0.0), (10.0, 4.0), (6.0, 4.0))


def _rooms(project_key="PROJECT-1"):
    service = ProjectRoomService()
    service.set_project_context(project_key)
    result = service.accept(
        "SYS-1",
        (
            RoomCandidate("CAD-ROOM-A", "Office A", SQUARE_A, source_drawing="plan.dxf"),
            RoomCandidate("CAD-ROOM-B", "Office B", SQUARE_B, source_drawing="plan.dxf"),
        ),
    )
    assert result.ok
    return service, result.accepted


def _cad_request(rooms, *, project_key="PROJECT-1", fingerprint="fp-1"):
    room_a, room_b = rooms
    cad = CadImport(
        path="plan.dxf",
        version="AC1027",
        units="feet",
        scale_to_target=1.0,
        target_units="feet",
        entities=(
            CadEntity("DUCT-A", CadEntityKind.LINE, "SUPPLY", ((0.0, 0.0), (10.0, 0.0))),
            CadEntity("DUCT-B", CadEntityKind.LINE, "SUPPLY", ((10.0, 0.0), (20.0, 10.0))),
            CadEntity("DUCT-C", CadEntityKind.LINE, "SUPPLY", ((10.0, 0.0), (20.0, -10.0))),
            CadEntity(
                "TERM-A",
                CadEntityKind.INSERT,
                "DIFFUSER",
                ((20.0, 10.0),),
                block_name="DIFFUSER",
            ),
            CadEntity(
                "TERM-B",
                CadEntityKind.INSERT,
                "DIFFUSER",
                ((20.0, -10.0),),
                block_name="DIFFUSER",
            ),
        ),
        layers=("SUPPLY", "DIFFUSER"),
    )
    mapping = CadNetworkMapping(
        network_id="NET-1",
        network_type="SUPPLY",
        source_or_sink_coordinate=(0.0, 0.0),
        segment_handles=("DUCT-A", "DUCT-B", "DUCT-C"),
        terminal_mappings=(
            CadTerminalMapping(
                "TERM-A",
                "TERM-A-CANONICAL",
                100.0,
                (20.0, 10.0),
                EngineeringCategory.DIFFUSER,
                room_a.project_room_id,
            ),
            CadTerminalMapping(
                "TERM-B",
                "TERM-B-CANONICAL",
                120.0,
                (20.0, -10.0),
                EngineeringCategory.DIFFUSER,
                room_b.project_room_id,
            ),
        ),
    )
    return CadRelationshipImport(
        identity=CadDrawingIdentity("DRAWING-1", "SESSION-1", "rev-1", fingerprint),
        cad_import=cad,
        mapping=mapping,
        layer_mapping=LayerMapping(
            {
                "SUPPLY": EngineeringCategory.SUPPLY_DUCT,
                "DIFFUSER": EngineeringCategory.DIFFUSER,
            }
        ),
        placements=(
            CadTerminalPlacement(
                "PLACEMENT-A",
                room_a.project_room_id,
                "TERM-A-CANONICAL",
                AirTerminalKind.DIFFUSER,
                "TERM-A",
            ),
            CadTerminalPlacement(
                "PLACEMENT-B",
                room_b.project_room_id,
                "TERM-B-CANONICAL",
                AirTerminalKind.DIFFUSER,
                "TERM-B",
            ),
        ),
        system_id="SYS-1",
    )


def _import_fixture(rooms):
    request = _cad_request(rooms)
    result = import_cad_relationships(request, project_key="PROJECT-1")
    return request, result


def _document(path_key, room_service, registry, *, page_data=None):
    engineering_data = {
        "unified_room_registry": room_service.to_dict(),
        "project_relationships": registry.to_dict(),
    }
    if page_data is not None:
        engineering_data.update(page_data)
    return create_project_document(
        {},
        {
            "diffuser_application": "Office (Private)",
            "diffuser_type": "Circular (CCD)",
            "diffuser_max_nc": 35.0,
            "diffuser_max_dp_inwg": 0.20,
            "energy_hours_per_year": 2000,
            "energy_tariff": "0.20",
            "energy_currency": "USD",
            "diffuser_room_width_ft": 20.0,
            "diffuser_room_length_ft": 20.0,
            "diffuser_ceiling_height_ft": 10.0,
        },
        systems=[],
        project_name="Slice6",
        engineering_data=engineering_data,
    )


def test_full_cad_relationship_save_open_restore_and_revalidate(tmp_path):
    service, rooms = _rooms()
    request, imported = _import_fixture(rooms)
    registry = imported.registry

    room_terminal = next(
        item
        for item in registry.relationships
        if item.relationship_type is RelationshipType.ROOM_TERMINAL
        and item.room_id == rooms[0].project_room_id
    )
    registry = registry.with_status(
        room_terminal.relationship_id,
        RelationshipStatus.STALE,
        stale_reasons=("source revision under review",),
        actor="acceptance",
        reason="Exercise persisted status history",
    )
    registry = registry.with_status(
        room_terminal.relationship_id,
        RelationshipStatus.RESOLVED,
        actor="acceptance",
        reason="Explicitly reviewed source revision",
    )
    before = registry.to_dict()
    inputs = {
        "project_key": "PROJECT-1",
        "project_rooms": service,
        "room_layouts_by_system": {
            "SYS-1": [
                {
                    "canonical_room_id": room.project_room_id,
                    "diffusers": [{"id": placement_id}],
                    "returns": [],
                    "indoor_units": [],
                }
                for room, placement_id in zip(rooms, ("PLACEMENT-A", "PLACEMENT-B"))
            ]
        },
        "networks": (imported.network,),
        "cad_drawings": (CadDrawingContext("DRAWING-1", request.cad_import, "SESSION-1"),),
        "network_system_ids": {"NET-1": "SYS-1"},
    }
    assert validate_project_relationships(registry, **inputs).diagnostics == ()

    path = tmp_path / "slice6.ductdx"
    save_project(path, _document("PROJECT-1", service, registry))
    restored_document = load_project(path)
    restored = restore_project_relationships(restored_document)

    assert restored.to_dict() == before
    assert restored.project_key == "PROJECT-1"
    assert {room.project_room_id for room in rooms} == {
        item.project_room_id for item in service.list_all_rooms()
    }
    assert [item.relationship_id for item in restored.relationships] == [
        item.relationship_id for item in registry.relationships
    ]
    assert restored.get(room_terminal.relationship_id).status_history == (
        registry.get(room_terminal.relationship_id).status_history
    )
    assert restored.get(room_terminal.relationship_id).metadata["cad_drawing_id"] == "DRAWING-1"
    assert validate_project_relationships(restored, **inputs).diagnostics == ()

    save_project(path, _document("PROJECT-1", service, restored))
    assert restore_project_relationships(load_project(path)).to_dict() == before


def test_malformed_relationship_payload_fails_before_restoration(tmp_path):
    service, rooms = _rooms()
    _, imported = _import_fixture(rooms)
    document = _document("PROJECT-1", service, imported.registry)
    document["engineering_data"]["project_relationships"]["relationships"][0]["status"] = (
        "not-a-status"
    )
    path = tmp_path / "malformed.ductdx"
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(ProjectFileError, match="project_relationships is invalid"):
        load_project(path)
    assert not list(tmp_path.glob(".malformed.ductdx.*.tmp"))


def test_app_project_switching_replaces_relationship_registry_without_leakage(
    tmp_path, monkeypatch
):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox
    import main

    app = QApplication.instance() or QApplication([])
    window = main.App()
    window._project_dirty = False
    window._confirm_project_discard = lambda: True
    monkeypatch.setattr(
        QMessageBox, "critical", staticmethod(lambda *args, **kwargs: QMessageBox.Ok)
    )

    try:
        service_a, rooms_a = _rooms("A")
        _, imported_a = _import_fixture(rooms_a)
        service_b, rooms_b = _rooms("B")
        _, imported_b = _import_fixture(rooms_b)
        project_a = tmp_path / "project-a.ductdx"
        project_b = tmp_path / "project-b.ductdx"
        page_data = {
            "duct_design": window.duct_design_page.to_project_data(),
            "cad": window.cad_page.to_project_data(),
        }
        save_project(
            project_a,
            _document(
                str(project_a.resolve()), service_a, imported_a.registry, page_data=page_data
            ),
        )
        save_project(
            project_b,
            _document(
                str(project_b.resolve()), service_b, imported_b.registry, page_data=page_data
            ),
        )

        assert window.open_project(str(project_a))
        ids_a = {item.relationship_id for item in window.project_relationships.relationships}
        room_ids_a = {room.project_room_id for room in window.project_room_service.list_all_rooms()}
        assert ids_a
        assert window.open_project(str(project_b))
        ids_b = {item.relationship_id for item in window.project_relationships.relationships}
        room_ids_b = {room.project_room_id for room in window.project_room_service.list_all_rooms()}
        assert ids_b and ids_b != ids_a
        assert room_ids_b and room_ids_b != room_ids_a

        # Relationships whose identity does not include a project room remain
        # stable across project imports. ROOM_NETWORK is intentionally keyed
        # by (room_id, network_id), so its IDs must follow each project's
        # distinct canonical room IDs rather than leak across projects.
        non_room_network_a = {
            item.relationship_id
            for item in imported_a.registry.relationships
            if item.relationship_type is not RelationshipType.ROOM_NETWORK
        }
        non_room_network_b = {
            item.relationship_id
            for item in imported_b.registry.relationships
            if item.relationship_type is not RelationshipType.ROOM_NETWORK
        }
        assert non_room_network_a == non_room_network_b

        room_network_a = {
            (item.room_id, item.network_id)
            for item in imported_a.registry.relationships
            if item.relationship_type is RelationshipType.ROOM_NETWORK
        }
        room_network_b = {
            (item.room_id, item.network_id)
            for item in imported_b.registry.relationships
            if item.relationship_type is RelationshipType.ROOM_NETWORK
        }
        assert {room_id for room_id, _ in room_network_a} == room_ids_a
        assert {room_id for room_id, _ in room_network_b} == room_ids_b
        assert {network_id for _, network_id in room_network_a} == {
            network_id for _, network_id in room_network_b
        }
        assert not room_ids_a & room_ids_b
        assert imported_a.registry.to_dict() != imported_b.registry.to_dict()
        assert window.open_project(str(project_a))
        assert {
            item.relationship_id for item in window.project_relationships.relationships
        } == ids_a
        assert {
            room.project_room_id for room in window.project_room_service.list_all_rooms()
        } == room_ids_a
    finally:
        window._shutdown_accepted = True
        window.close()
        app.processEvents()


def test_failed_app_open_preserves_active_relationship_registry(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox
    import main

    app = QApplication.instance() or QApplication([])
    window = main.App()
    window._project_dirty = False
    window._confirm_project_discard = lambda: True
    monkeypatch.setattr(
        QMessageBox, "critical", staticmethod(lambda *args, **kwargs: QMessageBox.Ok)
    )
    try:
        service, rooms = _rooms("A")
        _, imported = _import_fixture(rooms)
        valid = tmp_path / "valid.ductdx"
        page_data = {
            "duct_design": window.duct_design_page.to_project_data(),
            "cad": window.cad_page.to_project_data(),
        }
        save_project(
            valid,
            _document(str(valid.resolve()), service, imported.registry, page_data=page_data),
        )
        assert window.open_project(str(valid))
        before = window.project_relationships.to_dict()
        broken = tmp_path / "broken.ductdx"
        payload = _document(str(broken.resolve()), service, imported.registry, page_data=page_data)
        payload["engineering_data"]["project_relationships"] = {"contract": "invalid"}
        broken.write_text(json.dumps(payload), encoding="utf-8")
        assert not window.open_project(str(broken))
        assert window.project_relationships.to_dict() == before
        assert {room.project_room_id for room in window.project_room_service.list_all_rooms()} == {
            room.project_room_id for room in rooms
        }
    finally:
        window._shutdown_accepted = True
        window.close()
        app.processEvents()
