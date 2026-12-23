"""Regression tests for OpenFOAM room-case input validation and mesh naming."""
import pytest
from pathlib import Path
import subprocess

from air_distribution.openfoam import (
    CFDSettings, DiffuserInlet, OpenFOAMError, ReturnOutlet,
    _case_files, _gmsh_geometry, _parse_solver_residuals, run_openfoam, validate_inputs,
)
from room_geometry import RoomGeometry


@pytest.fixture
def geometry():
    return RoomGeometry.from_vertices(
        [(0, 0), (5, 0), (5, 4), (0, 4)], 3.0)


@pytest.fixture
def terminals():
    return (
        (DiffuserInlet("D1", 1.0, 1.0, 300, 0.15),
         DiffuserInlet("D2", 4.0, 3.0, 300, 0.15)),
        (ReturnOutlet("R1", 2.5, 2.0, 300, 0.20),
         ReturnOutlet("R2", 4.0, 1.0, 300, 0.20)),
    )


def test_valid_balanced_room_boundary_conditions(geometry, terminals):
    validate_inputs(geometry, *terminals, CFDSettings())


def test_supply_return_mass_imbalance_is_rejected(geometry, terminals):
    inlets, returns = terminals
    bad_returns = (returns[0], ReturnOutlet("R2", 4, 1, 100, 0.2))
    with pytest.raises(OpenFOAMError, match="imbalance"):
        validate_inputs(geometry, inlets, bad_returns, CFDSettings())


def test_terminal_outside_room_is_rejected(geometry, terminals):
    inlets, returns = terminals
    bad = (DiffuserInlet("D3", 8, 8, 600, 0.15),)
    with pytest.raises(OpenFOAMError, match="outside"):
        validate_inputs(geometry, bad, returns, CFDSettings())


def test_non_unit_or_upward_inlet_direction_is_rejected(geometry, terminals):
    _, returns = terminals
    inlet = (DiffuserInlet("D1", 1, 1, 600, 0.15, 0, 0, 1),)
    with pytest.raises(OpenFOAMError, match="discharge"):
        validate_inputs(geometry, inlet, returns, CFDSettings())


def test_invalid_outlet_size_is_rejected(geometry, terminals):
    inlets, _ = terminals
    returns = (ReturnOutlet("R1", 2.5, 2, 600, 0),)
    with pytest.raises(OpenFOAMError, match="diameter"):
        validate_inputs(geometry, inlets, returns, CFDSettings())


def test_gmsh_geometry_contains_named_terminal_patches(geometry, terminals):
    inlets, returns = terminals
    script = _gmsh_geometry(geometry, inlets, returns, 0.15)
    assert 'Physical Surface("supply_D1")' in script
    assert 'Physical Surface("supply_D2")' in script
    assert 'Physical Surface("return_R1")' in script
    assert 'Physical Surface("return_R2")' in script
    assert 'Physical Surface("walls")' in script
    assert 'Physical Surface("floor")' in script
    assert 'Physical Surface("ceiling")' in script
    assert "walls[] = {out[2], out[3], out[4], out[5]}" in script
    assert 'Physical Volume("room")' in script


def test_gmsh_geometry_preserves_irregular_room_polygon():
    room = RoomGeometry.from_vertices(
        [(0, 0), (5, 0), (5, 2), (3, 2), (3, 4), (0, 4)], 3.0)
    inlets = (DiffuserInlet("D1", 1, 1, 600, 0.15),)
    returns = (ReturnOutlet("R1", 2, 1, 600, 0.2),)
    script = _gmsh_geometry(room, inlets, returns, 0.12)
    assert "Point(6)" in script
    assert "BooleanFragments" in script
    assert "Mesh 3;" in script


def test_missing_terminal_lists_are_rejected(geometry):
    with pytest.raises(OpenFOAMError, match="Supply Diffuser"):
        validate_inputs(geometry, (), (), CFDSettings())


def test_solver_settings_must_be_positive(geometry, terminals):
    with pytest.raises(OpenFOAMError, match="Mesh size"):
        validate_inputs(geometry, *terminals, CFDSettings(mesh_size_m=0))


def test_direction_vector_must_be_normalized(geometry, terminals):
    _, returns = terminals
    inlets = (DiffuserInlet("D1", 1, 1, 600, 0.15, 1, 0, -1),)
    with pytest.raises(OpenFOAMError, match="unit vector"):
        validate_inputs(geometry, inlets, returns, CFDSettings())


def test_solver_residual_parser_uses_last_iteration(tmp_path):
    log = tmp_path / "solver.log"
    log.write_text(
        "Solving for Ux, Initial residual = 0.1, Final residual = 0.001\n"
        "Solving for Ux, Initial residual = 0.01, Final residual = 0.00001\n"
        "Solving for p_rgh, Initial residual = 0.2, Final residual = 0.00002\n"
    )
    assert _parse_solver_residuals(log) == {"Ux": 1e-5, "p_rgh": 2e-5}


def test_case_files_apply_supply_and_return_velocity_boundaries(tmp_path, terminals):
    inlets, returns = terminals
    _case_files(tmp_path, inlets, returns, CFDSettings())
    velocity = (tmp_path / "0" / "U").read_text()
    temperature = (tmp_path / "0" / "T").read_text()
    assert "supply_D1 { type fixedValue;" in velocity
    assert "return_R1 { type fixedValue;" in velocity
    assert "walls { type noSlip; }" in velocity
    assert "supply_D1 { type fixedValue;" in temperature
    assert "walls { type zeroGradient; }" in temperature
    assert (tmp_path / "0" / "k").is_file()
    assert (tmp_path / "0" / "epsilon").is_file()
    pressure = (tmp_path / "0" / "p_rgh").read_text()
    alphat = (tmp_path / "0" / "alphat").read_text()
    assert "dimensions [0 2 -2 0 0 0 0]" in pressure
    assert "dimensions [0 2 -1 0 0 0 0]" in alphat
    assert "fixedFluxPressure" in pressure


def test_overlapping_terminal_patches_are_rejected(geometry):
    inlets = (DiffuserInlet("D1", 1, 1, 300, 0.2),
              DiffuserInlet("D2", 1.1, 1, 300, 0.2))
    returns = (ReturnOutlet("R1", 3, 2, 600, 0.2),)
    with pytest.raises(OpenFOAMError, match="overlap"):
        validate_inputs(geometry, inlets, returns, CFDSettings())


def test_terminal_footprint_must_fit_inside_room(geometry):
    inlets = (DiffuserInlet("D1", 0.05, 1, 600, 0.2),)
    returns = (ReturnOutlet("R1", 3, 2, 600, 0.2),)
    with pytest.raises(OpenFOAMError, match="footprint"):
        validate_inputs(geometry, inlets, returns, CFDSettings())


def test_openfoam_orchestration_accepts_only_checked_case(tmp_path, terminals, geometry, monkeypatch):
    import air_distribution.openfoam as openfoam

    monkeypatch.setattr(openfoam, "_which", lambda name: name)
    def fake_run(command, cwd=None, stdout=None, stderr=None, **kwargs):
        if command[0] == "gmshToFoam":
            mesh = Path(cwd) / "constant" / "polyMesh"
            mesh.mkdir(parents=True, exist_ok=True)
            patches = ["supply_D1", "supply_D2", "return_R1", "return_R2", "walls", "floor", "ceiling"]
            (mesh / "boundary").write_text(
                str(len(patches)) + "\n(\n" + "\n".join(
                    f"{name}\n{{\n type patch;\n nFaces 1;\n startFace 0;\n}}"
                    for name in patches) + "\n)\n")
            (mesh / "owner").write_text("FoamFile\n{ class labelList; }\n123\n(\n0\n)\n")
        elif command[0] == "buoyantBoussinesqSimpleFoam":
            stdout.write(
                "Solving for Ux, Initial residual = 0.1, Final residual = 1e-6\n"
                "Solving for Uy, Initial residual = 0.1, Final residual = 1e-6\n"
                "Solving for Uz, Initial residual = 0.1, Final residual = 1e-6\n"
                "Solving for p_rgh, Initial residual = 0.1, Final residual = 1e-6\n"
                "Solving for T, Initial residual = 0.1, Final residual = 1e-6\n"
                "Solving for k, Initial residual = 0.1, Final residual = 1e-6\n"
                "Solving for epsilon, Initial residual = 0.1, Final residual = 1e-6\n")
        return subprocess.CompletedProcess(command, 0, "", "")

    def fake_export(case, room):
        result = Path(case) / "room_designer_field_samples.csv"
        result.write_text(
            "point_id,x_m,y_m,z_m,local_temperature_c,local_velocity_m_s,occupied_zone\n"
            "P1,1,1,0.1,22,0.12,true\nP2,2,2,1.1,23,0.18,true\n"
            "P3,3,2,1.7,24,0.2,true\nP4,4,3,1.1,23,0.16,true\n")
        return result

    monkeypatch.setattr(openfoam.subprocess, "run", fake_run)
    monkeypatch.setattr(openfoam, "export_occupied_zone_samples", fake_export)
    monkeypatch.setattr(openfoam, "_mesh_cell_count", lambda case: 123)
    inlets, returns = terminals
    result = run_openfoam(geometry, inlets, returns, CFDSettings(), tmp_path)
    assert result.converged is True
    assert result.mesh_cells == 123
    assert result.sample_count == 4
    assert result.residuals["p_rgh"] == 1e-6
    assert (Path(result.case_directory) / "checkMesh.log").is_file()
    assert (Path(result.case_directory) / "room_designer_cfd_manifest.json").is_file()
    boundary = (Path(result.case_directory) / "constant" / "polyMesh" / "boundary").read_text()
    assert "walls\n{\n type wall;" in boundary


def test_mesh_must_resolve_smallest_terminal_diameter(geometry, terminals):
    with pytest.raises(OpenFOAMError, match="3 cells across"):
        validate_inputs(geometry, *terminals, CFDSettings(mesh_size_m=0.1))
