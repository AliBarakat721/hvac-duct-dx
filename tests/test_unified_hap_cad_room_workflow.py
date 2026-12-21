"""Cross-source acceptance: one HAP room and one CAD room share one canonical ID.

This guards the real integration seam that independent HAP and CAD adapter
tests do not cover: the selected CAD room, imported HAP engineering values,
and the Phase 3 equipment requirement must resolve to the same ProjectRoom.
"""
from copy import deepcopy
from pathlib import Path

import pytest

from duct_design.cad.models import CadEntity, CadEntityKind, CadImport
from equipment_selection.room_adapter import requirement_from_room_engineering
from integration.cad_relationship_adapters import CadDrawingIdentity
from integration.cad_room_synchronization import (
    CadRoomMapping,
    CadRoomSynchronization,
    synchronize_cad_rooms,
)
from integration.hap_room_synchronization import (
    HapRoomMapping,
    HapRoomSynchronizationRequest,
    synchronize_hap_rooms,
)
from integration.project_room_service import ProjectRoomService
from room_engineering import import_hap_report


ROOT = Path(__file__).resolve().parents[1]
HAP_FIXTURE = ROOT / "tests" / "hap" / "fixtures" / "G01.RTF"
ROOM_POLYGON = ((0.0, 0.0), (5.0, 0.0), (5.0, 4.0), (0.0, 4.0))


def test_hap_and_selected_cad_room_feed_same_canonical_equipment_requirement():
    assert HAP_FIXTURE.is_file()
    _parsed, hap_result = import_hap_report(HAP_FIXTURE)
    assert hap_result.rooms
    hap_room = hap_result.rooms[0]
    source_room_id = str(
        hap_room.extraction_metadata.get("hap_source_identity") or hap_room.room_id
    )
    system_id = str(hap_room.system_id)
    canonical_id = "PROJECT-ROOM-G01-001"
    project_key = "source-to-duct-e2e"

    service = ProjectRoomService()
    service.set_project_context(project_key)

    cad_import = CadImport(
        path="selected-plan.dxf",
        version="AC1027",
        units="m",
        scale_to_target=1.0,
        target_units="m",
        layers=("A-ROOM",),
        entities=(
            CadEntity(
                "ROOM-POLY-001",
                CadEntityKind.LWPOLYLINE,
                "A-ROOM",
                ROOM_POLYGON,
                closed=True,
            ),
        ),
    )
    cad_request = CadRoomSynchronization(
        identity=CadDrawingIdentity(
            drawing_id="PLAN-G01",
            session_id="PLAN-G01-SESSION",
            revision="sha256:fixture",
            import_fingerprint="fixture",
        ),
        cad_import=cad_import,
        system_id=system_id,
        project_key=project_key,
        mappings=(
            CadRoomMapping(
                source_room_id="CAD-ROOM-G01-001",
                project_room_id=canonical_id,
                name=hap_room.room_name,
                exterior_polygon_m=ROOM_POLYGON,
                source_entity_handles=("ROOM-POLY-001",),
                source_layers=("A-ROOM",),
            ),
        ),
    )
    cad_result = synchronize_cad_rooms(cad_request, service)
    assert cad_result.synchronized_room_ids == (canonical_id,)

    hap_request = HapRoomSynchronizationRequest(
        rooms=tuple(hap_result.rooms),
        mappings=(
            HapRoomMapping(
                source_room_id=source_room_id,
                project_room_id=canonical_id,
                source_project_id=project_key,
                source_revision=1,
                actor="integration-test",
                reason="HAP report room explicitly mapped to selected CAD room",
            ),
        ),
        source_identity=hap_result.source_report or "G01.RTF#fixture",
        project_key=project_key,
        source_revision=1,
    )
    hap_sync_result = synchronize_hap_rooms(service, hap_request)
    assert hap_sync_result.mapped_room_ids == (canonical_id,)
    assert hap_sync_result.unresolved_source_room_ids == ()

    canonical = service.get(system_id, canonical_id)
    assert canonical is not None
    relationship = service.relationship(canonical_id)
    mappings = relationship["source_mappings"]
    assert mappings["cad"]["status"] == "confirmed"
    assert mappings["cad"]["source_id"] == "CAD-ROOM-G01-001"
    assert mappings["hap"]["status"] == "confirmed"
    assert mappings["hap"]["source_id"] == source_room_id
    assert relationship["engineering"]["room_id"] == hap_room.room_id
    assert relationship["engineering"]["source_report"] == hap_result.source_report

    # The downstream equipment requirement uses the canonical ProjectRoom ID,
    # while every load/airflow value and source reference remains HAP-derived.
    canonical_engineering = deepcopy(hap_room)
    canonical_engineering.room_id = canonical.project_room_id
    canonical_engineering.system_id = canonical.system_id
    requirement = requirement_from_room_engineering(
        canonical_engineering,
        system_id=canonical.system_id,
        required_esp_inwg=0.15,
        required_esp_source_reference="G01.RTF / documented system ESP",
        required_esp_source_kind="HAP_IMPORT",
    )
    assert requirement.room_id == canonical.project_room_id
    assert requirement.system_id == canonical.system_id
    # G01.RTF provides sensible space load and supply airflow, but its
    # space-level total cooling load is explicitly missing. Preserve that
    # source limitation: the equipment requirement must remain incomplete
    # instead of inventing a total capacity from the system-level coil load.
    assert requirement.required_total_capacity_btuh == 0
    assert requirement.required_sensible_capacity_btuh == pytest.approx(21300.0)
    assert requirement.required_airflow_cfm == pytest.approx(995.0)
    assert requirement.status.value == "incomplete"
    assert any(
        issue.field == "required_total_capacity_btuh"
        for issue in requirement.issues
    )
    assert requirement.provenance["room_id"] == canonical.project_room_id
    assert (
        requirement.provenance["extraction_metadata"]["hap_source_identity"]
        == source_room_id
    )
    assert requirement.provenance["source_report"] == hap_result.source_report
