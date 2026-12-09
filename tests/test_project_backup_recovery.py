import os
from pathlib import Path

import pytest

import project_persistence
from project_persistence import (
    ProjectFileError,
    create_project_document,
    load_project,
    load_project_backup,
    project_backup_path,
    save_project,
)


def _settings():
    return {
        "diffuser_application": "office_priv",
        "diffuser_type": "Circular (CCD)",
        "diffuser_max_nc": 35.0,
        "diffuser_max_dp_inwg": 0.20,
        "energy_hours_per_year": 2000,
        "energy_tariff": "0.20",
        "energy_currency": "USD",
        "diffuser_room_width_ft": 20.0,
        "diffuser_room_length_ft": 20.0,
        "diffuser_ceiling_height_ft": 10.0,
    }


def _document(name):
    return create_project_document({}, _settings(), project_name=name)


def test_save_rotates_one_valid_backup_and_recovery_is_explicit(tmp_path):
    path = tmp_path / "project.ductdx"
    first = _document("First")
    second = _document("Second")
    third = _document("Third")

    save_project(path, first)
    backup = project_backup_path(path)
    assert not backup.exists()

    save_project(path, second)
    assert load_project(path)["metadata"]["project_name"] == "Second"
    assert load_project_backup(path)["metadata"]["project_name"] == "First"

    save_project(path, third)
    assert load_project(path)["metadata"]["project_name"] == "Third"
    assert load_project_backup(path)["metadata"]["project_name"] == "Second"
    assert len(list(tmp_path.glob(".*.tmp"))) == 0


def test_save_refuses_to_replace_corrupt_current_project_or_backup(tmp_path):
    path = tmp_path / "project.ductdx"
    save_project(path, _document("First"))
    save_project(path, _document("Second"))
    backup = project_backup_path(path)
    backup_bytes = backup.read_bytes()
    corrupt_current = b'{"format":"duct-dx-project",'
    path.write_bytes(corrupt_current)

    with pytest.raises(ProjectFileError, match="Existing project is invalid"):
        save_project(path, _document("Third"))

    assert path.read_bytes() == corrupt_current
    assert backup.read_bytes() == backup_bytes
    assert load_project_backup(path)["metadata"]["project_name"] == "First"
    assert len(list(tmp_path.glob(".*.tmp"))) == 0


def test_invalid_new_document_does_not_rotate_backup_or_replace_project(tmp_path):
    path = tmp_path / "project.ductdx"
    save_project(path, _document("First"))
    save_project(path, _document("Second"))
    current_bytes = path.read_bytes()
    backup_bytes = project_backup_path(path).read_bytes()
    invalid = _document("Invalid")
    invalid["schema_version"] = 999

    with pytest.raises(ProjectFileError, match="newer than supported"):
        save_project(path, invalid)

    assert path.read_bytes() == current_bytes
    assert project_backup_path(path).read_bytes() == backup_bytes
    assert len(list(tmp_path.glob(".*.tmp"))) == 0


def test_failed_active_replace_keeps_active_and_rotated_backup_valid(
    tmp_path, monkeypatch
):
    path = tmp_path / "project.ductdx"
    save_project(path, _document("First"))
    current_bytes = path.read_bytes()
    real_replace = os.replace

    def fail_active_replace(source, destination):
        if Path(destination) == path:
            raise OSError("simulated active-project replace failure")
        return real_replace(source, destination)

    monkeypatch.setattr(project_persistence.os, "replace", fail_active_replace)
    with pytest.raises(ProjectFileError, match="simulated active-project replace failure"):
        save_project(path, _document("Second"))

    assert path.read_bytes() == current_bytes
    assert load_project_backup(path)["metadata"]["project_name"] == "First"
    assert len(list(tmp_path.glob(".*.tmp"))) == 0
