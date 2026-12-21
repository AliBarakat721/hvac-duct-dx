"""Regression tests for the canonical room-allocation downstream source."""
import pytest

from integration.airflow_allocation import (
    AirflowAllocationError,
    AirflowAllocationRecord,
    resolve_room_allocation_records,
)


def _record(room_id: str, airflow: float, *, system_id: str = "SYS-1") -> dict:
    return AirflowAllocationRecord(
        equipment_id="EQ-1",
        project_room_id=room_id,
        allocated_airflow=airflow,
        airflow_unit="CFM",
        system_id=system_id,
        indoor_unit_id="IDU-1",
        allocation_revision=2,
    ).to_dict()


def test_cart_room_allocation_records_override_stale_p4_mirror_and_preserve_other_systems():
    cart = {
        "SYS-1": {
            "room_allocation_records": [
                _record("ROOM-A", 396.0),
                _record("ROOM-B", 596.0),
            ]
        }
    }
    p4_state = {
        "airflow_allocations": [
            _record("ROOM-A", 380.0),
            _record("ROOM-B", 612.0),
            _record("ROOM-C", 250.0, system_id="SYS-2"),
        ]
    }

    resolved = resolve_room_allocation_records(cart, p4_state, "SYS-1")

    by_room = {
        row["project_room_id"]: row["allocated_airflow_cfm"]
        for row in resolved
    }
    assert by_room == {
        "ROOM-C": pytest.approx(250.0),
        "ROOM-A": pytest.approx(396.0),
        "ROOM-B": pytest.approx(596.0),
    }
    assert sum(by_room[room] for room in ("ROOM-A", "ROOM-B")) == pytest.approx(992.0)


def test_explicit_empty_cart_allocation_records_block_stale_p4_fallback():
    cart = {"SYS-1": {"room_allocation_records": []}}
    p4_state = {"airflow_allocations": [_record("ROOM-A", 396.0)]}

    with pytest.raises(AirflowAllocationError, match="explicit but empty"):
        resolve_room_allocation_records(cart, p4_state, "SYS-1")


def test_cart_allocation_records_reject_wrong_system_and_duplicate_room_identity():
    with pytest.raises(AirflowAllocationError, match="not 'SYS-1'"):
        resolve_room_allocation_records(
            {"SYS-1": {"room_allocation_records": [_record("ROOM-A", 396.0, system_id="SYS-2")]}},
            {},
            "SYS-1",
        )

    with pytest.raises(AirflowAllocationError, match="Duplicate room allocation"):
        resolve_room_allocation_records(
            {"SYS-1": {"room_allocation_records": [
                _record("ROOM-A", 396.0),
                _record("ROOM-A", 400.0),
            ]}},
            {},
            "SYS-1",
        )


def test_legacy_project_without_cart_records_keeps_p4_allocation_compatibility():
    legacy_rows = [_record("ROOM-A", 396.0), _record("ROOM-B", 596.0)]
    resolved = resolve_room_allocation_records({}, {"airflow_allocations": legacy_rows}, "SYS-1")

    assert resolved == tuple(legacy_rows)
