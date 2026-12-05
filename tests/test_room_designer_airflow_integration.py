import pytest

pytest.importorskip("PySide6")

from diffuser_airflow import parse_cfm_text
from room_designer import DiffuserPlacement, Room, Wall


def _room_with_diffusers():
    room = Room(
        name="Airflow integration",
        walls=[Wall(5.0, 0.0), Wall(4.0, 90.0), Wall(5.0, 180.0), Wall(4.0, 270.0)],
    )
    room.diffusers = [
        DiffuserPlacement("D1", 1.0, 1.0),
        DiffuserPlacement("D2", 3.0, 1.0),
        DiffuserPlacement("D3", 2.0, 3.0),
    ]
    return room


def test_room_designer_airflow_input_validation_and_round_trip():
    room = _room_with_diffusers()

    assert room.set_diffuser_airflow_text(0, "300") == 300.0
    assert room.set_diffuser_airflow_text(1, " 300 ") == 300.0
    assert parse_cfm_text("190") == 190.0
    assert room.set_diffuser_airflow_text(2, "190") == 190.0
    assert [d.airflow_cfm for d in room.diffusers] == [300.0, 300.0, 190.0]
    assert room.diffuser_airflow_messages(790.0) == ()

    payload = room.to_dict()
    assert [row["airflow_cfm"] for row in payload["diffusers"]] == [300.0, 300.0, 190.0]

    restored = Room.from_dict(payload)
    assert [d.airflow_cfm for d in restored.diffusers] == [300.0, 300.0, 190.0]
    assert restored.diffuser_airflow_messages(790.0) == ()


def test_room_designer_reports_missing_and_rejects_invalid_airflow():
    room = _room_with_diffusers()
    room.set_diffuser_airflow_text(0, "300")
    room.set_diffuser_airflow_text(1, "")

    messages = room.diffuser_airflow_messages(790.0)
    assert len(messages) == 1
    assert "#2" in messages[0] and "#3" in messages[0]

    with pytest.raises(ValueError, match="Invalid airflow for diffuser #1"):
        room.set_diffuser_airflow_text(0, "NaN")

    invalid_payload = room.to_dict()
    invalid_payload["diffusers"][0]["airflow_cfm"] = "inf"
    with pytest.raises(ValueError, match="Invalid airflow for diffuser #1"):
        Room.from_dict(invalid_payload)
