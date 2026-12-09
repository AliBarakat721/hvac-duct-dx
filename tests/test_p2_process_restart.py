"""P2 relationship persistence across independent Python processes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
TESTS_ROOT = REPOSITORY_ROOT / "tests"
sys.path.insert(0, str(REPOSITORY_ROOT))
sys.path.insert(0, str(TESTS_ROOT))

from duct_design.cad.models import (  # noqa: E402
    CadDiagnostic,
    CadEntity,
    CadEntityKind,
    CadImport,
)
from duct_design.orchestrator import network_from_mapping, to_primitive  # noqa: E402
from integration.project_relationships import RelationshipStatus  # noqa: E402
from integration.project_room_service import ProjectRoomService  # noqa: E402
from integration.referential_integrity import (  # noqa: E402
    CadDrawingContext,
    validate_project_relationships,
)
from project_persistence import (  # noqa: E402
    load_project,
    restore_project_relationships,
    restore_room_registry,
    save_project,
)
from test_p2_slice6_acceptance import _document, _import_fixture, _rooms  # noqa: E402


_ENDPOINT_FIELDS = (
    "room_id",
    "indoor_unit_id",
    "component_id",
    "cad_handle",
    "imported_room_id",
    "source_system_id",
    "system_id",
    "network_id",
    "terminal_id",
    "air_terminal_id",
    "air_terminal_kind",
    "node_id",
    "segment_ids",
)


def _relationship_snapshot(registry) -> list[dict[str, Any]]:
    return [
        {
            "relationship_id": item.relationship_id,
            "relationship_type": item.relationship_type.value,
            "status": item.status.value,
            "endpoints": {
                field: (
                    list(value)
                    if field == "segment_ids"
                    else value
                )
                for field in _ENDPOINT_FIELDS
                if (value := getattr(item, field)) is not None
            },
        }
        for item in sorted(registry.relationships, key=lambda relation: relation.relationship_id)
    ]


def _validation_result(report) -> dict[str, Any]:
    return {
        "is_valid": report.is_valid,
        "diagnostics": [
            {
                "code": item.code,
                "severity": item.severity.value,
                "message": item.message,
                "relationship_id": item.relationship_id,
                "entity_type": item.entity_type,
                "entity_id": item.entity_id,
                "source_context": item.source_context,
                "suggested_remediation": item.suggested_remediation,
            }
            for item in report.diagnostics
        ],
    }


def _cad_import_payload(cad_import: CadImport) -> dict[str, Any]:
    return {
        "path": cad_import.path,
        "version": cad_import.version,
        "units": cad_import.units,
        "scale_to_target": cad_import.scale_to_target,
        "target_units": cad_import.target_units,
        "layers": list(cad_import.layers),
        "diagnostics": [
            {
                "severity": item.severity,
                "code": item.code,
                "message": item.message,
                "handle": item.handle,
            }
            for item in cad_import.diagnostics
        ],
        "entities": [
            {
                "handle": item.handle,
                "kind": item.kind.value,
                "layer": item.layer,
                "geometry": [list(point) for point in item.geometry],
                "text": item.text,
                "block_name": item.block_name,
                "source_units": item.source_units,
                "bulges": list(item.bulges),
                "closed": item.closed,
                "rotation_deg": item.rotation_deg,
                "xscale": item.xscale,
                "yscale": item.yscale,
                "zscale": item.zscale,
                "rotation_verified": item.rotation_verified,
            }
            for item in cad_import.entities
        ],
    }


def _cad_import_from_payload(raw: dict[str, Any]) -> CadImport:
    return CadImport(
        path=raw["path"],
        version=raw["version"],
        units=raw["units"],
        scale_to_target=raw["scale_to_target"],
        target_units=raw["target_units"],
        layers=tuple(raw["layers"]),
        diagnostics=tuple(CadDiagnostic(**item) for item in raw["diagnostics"]),
        entities=tuple(
            CadEntity(
                handle=item["handle"],
                kind=CadEntityKind(item["kind"]),
                layer=item["layer"],
                geometry=tuple(tuple(point) for point in item["geometry"]),
                text=item["text"],
                block_name=item["block_name"],
                source_units=item["source_units"],
                bulges=tuple(item["bulges"]),
                closed=item["closed"],
                rotation_deg=item["rotation_deg"],
                xscale=item["xscale"],
                yscale=item["yscale"],
                zscale=item["zscale"],
                rotation_verified=item["rotation_verified"],
            )
            for item in raw["entities"]
        ),
    )


def _validation_inputs(document: dict[str, Any]):
    engineering = document["engineering_data"]
    context = engineering["p2_restart_cad_context"]
    cad_import = _cad_import_from_payload(context["cad_import"])
    network = network_from_mapping(engineering["p2_restart_network"])
    return {
        "project_key": "PROJECT-1",
        "project_rooms": ProjectRoomService(),
        "room_layouts_by_system": engineering["p2_restart_room_layouts"],
        "networks": (network,),
        "cad_drawings": (
            CadDrawingContext(
                context["drawing_id"],
                cad_import,
                context["session_id"],
            ),
        ),
        "network_system_ids": engineering["p2_restart_network_system_ids"],
    }


def _child_create(project_path: Path) -> None:
    room_service, rooms = _rooms("PROJECT-1")
    request, imported = _import_fixture(rooms)
    registry = imported.registry

    room_terminal = next(
        item
        for item in registry.relationships
        if item.relationship_type.value == "room_terminal" and item.room_id == rooms[0].project_room_id
    )
    registry = registry.with_status(
        room_terminal.relationship_id,
        RelationshipStatus.STALE,
        stale_reasons=("source revision under review",),
        actor="process-restart-test",
        reason="Exercise persisted status history",
    ).with_status(
        room_terminal.relationship_id,
        RelationshipStatus.RESOLVED,
        actor="process-restart-test",
        reason="Explicitly reviewed source revision",
    )
    room_layouts = {
        "SYS-1": [
            {
                "canonical_room_id": room.project_room_id,
                "diffusers": [{"id": placement_id}],
                "returns": [],
                "indoor_units": [],
            }
            for room, placement_id in zip(rooms, ("PLACEMENT-A", "PLACEMENT-B"))
        ]
    }
    page_data = {
        "p2_restart_network": to_primitive(imported.network),
        "p2_restart_network_system_ids": {"NET-1": "SYS-1"},
        "p2_restart_room_layouts": room_layouts,
        "p2_restart_cad_context": {
            "drawing_id": request.identity.drawing_id,
            "session_id": request.identity.session_id,
            "cad_import": _cad_import_payload(request.cad_import),
        },
    }
    document = _document(
        "PROJECT-1",
        room_service,
        registry,
        page_data=page_data,
    )
    validation_inputs = _validation_inputs(document)
    validation_inputs["project_rooms"] = room_service
    pre_save_validation = _validation_result(
        validate_project_relationships(registry, **validation_inputs)
    )
    save_project(project_path, document)

    print(
        json.dumps(
            {
                "relationships": _relationship_snapshot(registry),
                "validation": pre_save_validation,
            },
            sort_keys=True,
        )
    )


def _child_validate(project_path: Path) -> None:
    document = load_project(project_path)
    registry = restore_project_relationships(document)
    room_service = ProjectRoomService()
    room_service.restore_dict(
        restore_room_registry(document),
        project_key="PROJECT-1",
    )
    validation_inputs = _validation_inputs(document)
    validation_inputs["project_rooms"] = room_service
    validation = _validation_result(
        validate_project_relationships(registry, **validation_inputs)
    )
    print(
        json.dumps(
            {
                "relationships": _relationship_snapshot(registry),
                "validation": validation,
                "status": "PASS" if validation["is_valid"] else "INVALID",
            },
            sort_keys=True,
        )
    )


def _run_child(mode: str, project_path: Path) -> dict[str, Any]:
    environment = os.environ.copy()
    environment["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), mode, str(project_path)],
        cwd=REPOSITORY_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, (
        f"Child process {mode!r} failed with code {completed.returncode}.\n"
        f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
    )
    return json.loads(completed.stdout)


def test_p2_relationships_survive_separate_process_restart(tmp_path):
    project_path = tmp_path / "relationship-restart.ductdx"
    process_a = _run_child("create", project_path)
    process_b = _run_child("validate", project_path)

    assert process_a["relationships"]
    assert process_a["relationships"] == process_b["relationships"]
    assert len(process_b["relationships"]) == len(process_a["relationships"])
    assert process_a["validation"]["is_valid"] is True
    assert process_b["validation"] == process_a["validation"]
    assert process_b["status"] == "PASS"

    damaged_document = json.loads(project_path.read_text(encoding="utf-8"))
    room_registry = damaged_document["engineering_data"]["unified_room_registry"]
    removed_room = room_registry["rooms"].pop()
    assert removed_room["project_room_id"]
    damaged_path = tmp_path / "relationship-restart-missing-target.ductdx"
    damaged_path.write_text(json.dumps(damaged_document), encoding="utf-8")

    negative_control = _run_child("validate", damaged_path)
    assert negative_control["status"] == "INVALID"
    assert any(
        item["code"] == "missing_room_reference"
        for item in negative_control["validation"]["diagnostics"]
    )


if __name__ == "__main__":
    mode, raw_project_path = sys.argv[1:3]
    child_project_path = Path(raw_project_path)
    if mode == "create":
        _child_create(child_project_path)
    elif mode == "validate":
        _child_validate(child_project_path)
    else:
        raise SystemExit(f"Unknown child mode: {mode}")
