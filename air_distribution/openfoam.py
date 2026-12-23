"""OpenFOAM CFD case generation and execution for Room Designer.

Requires OpenFOAM (gmshToFoam, buoyantBoussinesqSimpleFoam) and Gmsh.
The module fails closed when geometry, boundary conditions, or solver output
cannot be validated; it never fabricates field samples.
"""
from __future__ import annotations

import csv
import json
import math
import re
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from room_geometry import RoomGeometry


class OpenFOAMError(RuntimeError):
    """Invalid CFD input, missing native dependency, or failed solver run."""


@dataclass(frozen=True)
class DiffuserInlet:
    diffuser_id: str
    x_m: float
    y_m: float
    airflow_cfm: float
    outlet_diameter_m: float
    direction_x: float = 0.0
    direction_y: float = 0.0
    direction_z: float = -1.0
    temperature_c: float = 14.0


@dataclass(frozen=True)
class ReturnOutlet:
    return_id: str
    x_m: float
    y_m: float
    airflow_cfm: float
    outlet_diameter_m: float


@dataclass(frozen=True)
class CFDSettings:
    room_control_temperature_c: float = 24.0
    mesh_size_m: float = 0.04
    end_time: int = 1500
    write_interval: int = 150
    turbulence_intensity: float = 0.05


@dataclass(frozen=True)
class CFDResult:
    case_directory: str
    mesh_cells: int
    solver: str
    sample_csv: str
    sample_count: int
    converged: bool
    elapsed_seconds: float
    residuals: dict[str, float]
    input_conditions: dict[str, object]
    provenance: str = "OpenFOAM buoyantBoussinesqSimpleFoam; Gmsh mesh"


def _finite_positive(value: float, label: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise OpenFOAMError(f"{label} must be finite and greater than zero.")
    return number


def _which(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise OpenFOAMError(
            f"Required executable '{name}' was not found. Install and source "
            "an OpenFOAM environment and install Gmsh before running CFD.")
    return path


def validate_inputs(
    geometry: RoomGeometry,
    inlets: tuple[DiffuserInlet, ...],
    returns: tuple[ReturnOutlet, ...],
    settings: CFDSettings,
) -> None:
    errors = geometry.validate()
    if errors:
        raise OpenFOAMError("Invalid room geometry: " + "; ".join(errors))
    if not inlets:
        raise OpenFOAMError("Place at least one Supply Diffuser before CFD.")
    if not returns:
        raise OpenFOAMError("Place at least one Return Grille before CFD.")
    if settings.mesh_size_m <= 0 or not math.isfinite(settings.mesh_size_m):
        raise OpenFOAMError("Mesh size must be finite and positive.")
    if settings.end_time <= 0 or settings.write_interval <= 0:
        raise OpenFOAMError("Solver end time and write interval must be positive.")
    if not 0.01 <= settings.turbulence_intensity <= 0.30:
        raise OpenFOAMError("Inlet turbulence intensity must be between 1% and 30%.")
    terminal_footprints = []
    for inlet in inlets:
        if not geometry.contains_point(inlet.x_m, inlet.y_m):
            raise OpenFOAMError(f"{inlet.diffuser_id} is outside the room footprint.")
        _finite_positive(inlet.airflow_cfm, f"{inlet.diffuser_id} airflow")
        diameter = _finite_positive(inlet.outlet_diameter_m, f"{inlet.diffuser_id} outlet diameter")
        radius = diameter / 2.0
        if geometry.distance_to_walls(inlet.x_m, inlet.y_m) < radius:
            raise OpenFOAMError(f"{inlet.diffuser_id} outlet footprint crosses the room boundary.")
        terminal_footprints.append((inlet.diffuser_id, inlet.x_m, inlet.y_m, radius))
        norm = math.sqrt(inlet.direction_x**2 + inlet.direction_y**2 + inlet.direction_z**2)
        if not math.isclose(norm, 1.0, rel_tol=1e-3, abs_tol=1e-3):
            raise OpenFOAMError(f"{inlet.diffuser_id} direction must be a unit vector.")
        if inlet.direction_z >= 0:
            raise OpenFOAMError(f"{inlet.diffuser_id} must discharge into the room.")
    for outlet in returns:
        if not geometry.contains_point(outlet.x_m, outlet.y_m):
            raise OpenFOAMError(f"{outlet.return_id} is outside the room footprint.")
        _finite_positive(outlet.airflow_cfm, f"{outlet.return_id} airflow")
        diameter = _finite_positive(outlet.outlet_diameter_m, f"{outlet.return_id} outlet diameter")
        radius = diameter / 2.0
        if geometry.distance_to_walls(outlet.x_m, outlet.y_m) < radius:
            raise OpenFOAMError(f"{outlet.return_id} outlet footprint crosses the room boundary.")
        terminal_footprints.append((outlet.return_id, outlet.x_m, outlet.y_m, radius))
    for index, first in enumerate(terminal_footprints):
        for second in terminal_footprints[index + 1:]:
            if math.hypot(first[1] - second[1], first[2] - second[2]) < first[3] + second[3]:
                raise OpenFOAMError(f"Terminal patches {first[0]} and {second[0]} overlap.")
    minimum_outlet_diameter = min(
        [item.outlet_diameter_m for item in inlets]
        + [item.outlet_diameter_m for item in returns])
    if settings.mesh_size_m > minimum_outlet_diameter / 3.0:
        raise OpenFOAMError(
            "Target mesh size is too coarse for the smallest terminal patch; "
            "use at least 3 cells across its effective diameter.")
    supply = sum(item.airflow_cfm for item in inlets)
    extract = sum(item.airflow_cfm for item in returns)
    if not math.isclose(supply, extract, rel_tol=0.005):
        raise OpenFOAMError(
            f"Supply/return imbalance: {supply:.1f} vs {extract:.1f} CFM. "
            "Balance the mass flow within 0.5% before solving.")


def _foam_header(class_name: str, obj: str) -> str:
    return (
        "FoamFile\n{ version 2.0; format ascii; "
        f"class {class_name}; object {obj}; }}\n"
    )


def _write(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def _gmsh_geometry(geometry: RoomGeometry, inlets, returns, mesh_size: float) -> str:
    points = geometry.vertices
    min_x, max_x, min_y, max_y = geometry.bounding_box
    eps = max(1e-5, mesh_size * 1e-3)
    lines = [
        'SetFactory("OpenCASCADE");',
        f"lc = {mesh_size:.8g};",
        f"Point(1) = {{{points[0][0]}, {points[0][1]}, 0, lc}};",
    ]
    for index, (x, y) in enumerate(points[1:], 2):
        lines.append(f"Point({index}) = {{{x:.9g}, {y:.9g}, 0, lc}};")
    n = len(points)
    for index in range(n):
        lines.append(f"Line({index+1}) = {{{index+1}, {(index+1)%n+1}}};")
    lines.extend([
        f"Curve Loop(1) = {{{', '.join(str(i) for i in range(1,n+1))}}};",
        "Plane Surface(1) = {1};",
        f"out[] = Extrude {{0, 0, {geometry.height_m:.9g}}} {{ Surface{{1}}; }};",
        "topSurface = out[0];",
        "roomVolume = out[1];",
    ])
    disk_tags = []
    patch_specs = []
    next_tag = 100
    for kind, items in (("supply", inlets), ("return", returns)):
        for item in items:
            radius = item.outlet_diameter_m / 2.0
            lines.append(
                f"Disk({next_tag}) = {{{item.x_m:.9g}, {item.y_m:.9g}, "
                f"{geometry.height_m:.9g}, {radius:.9g}, {radius:.9g}}};")
            disk_tags.append(next_tag)
            patch_specs.append((kind, item.diffuser_id if kind == "supply"
                                else item.return_id, item.x_m, item.y_m, radius))
            next_tag += 1
    lines.append(
        "frag[] = BooleanFragments{ Surface{topSurface}; Delete; }"
        f"{{ Surface{{{', '.join(map(str, disk_tags))}}}; Delete; }};")
    # The room volume is queried geometrically after the OCC fragmentation;
    # patch faces are then selected by their physical inlet/outlet footprints.
    lines.extend([
        f"roomVolumes[] = Volume In BoundingBox "
        f"{{{min_x-eps}, {min_y-eps}, -{eps}, {max_x+eps}, {max_y+eps}, "
        f"{geometry.height_m+eps}}};",
        'Physical Volume("room") = {roomVolumes[]};',
        f"floor[] = Surface In BoundingBox {{{min_x-eps}, {min_y-eps}, -{eps}, "
        f"{max_x+eps}, {max_y+eps}, {eps}}};",
        # Extrude returns the top surface, volume, then one lateral surface
        # for each source polygon edge. Select those lateral faces directly;
        # a shortened Z bounding box cannot select full-height wall faces.
        "walls[] = {" + ", ".join(f"out[{index}]" for index in range(2, n + 2)) + "};",
        f"top[] = Surface In BoundingBox {{{min_x-eps}, {min_y-eps}, "
        f"{geometry.height_m-eps}, {max_x+eps}, {max_y+eps}, "
        f"{geometry.height_m+eps}}};",
    ])
    patch_vars = []
    for index, (kind, ident, x, y, radius) in enumerate(patch_specs):
        var = f"patch{index}"
        lines.append(
            f"{var}[] = Surface In BoundingBox {{{x-radius-eps}, {y-radius-eps}, "
            f"{geometry.height_m-eps}, {x+radius+eps}, {y+radius+eps}, "
            f"{geometry.height_m+eps}}};")
        lines.append(f"Physical Surface(\"{kind}_{ident}\") = {{{var}[]}};")
        patch_vars.append(var)
    subtraction = "".join(f" top[] -= {var}[];" for var in patch_vars)
    lines.append(subtraction)
    lines.extend([
        'Physical Surface("floor") = {floor[]};',
        'Physical Surface("walls") = {walls[]};',
        'Physical Surface("ceiling") = {top[]};',
        "Mesh.MshFileVersion = 2.2;",
        "Mesh.Algorithm3D = 1;",
        "Mesh.MeshSizeMin = lc; Mesh.MeshSizeMax = lc;",
        "Mesh 3;",
        'Save "room_mesh.msh";',
    ])
    return "\n".join(lines) + "\n"


def _case_files(case: Path, inlets, returns, settings: CFDSettings) -> None:
    patches = []
    for inlet in inlets:
        patches.append((f"supply_{inlet.diffuser_id}", inlet, "supply"))
    for outlet in returns:
        patches.append((f"return_{outlet.return_id}", outlet, "return"))
    boundary = []
    u_boundary = []
    t_boundary = []
    p_boundary = []
    for name, item, kind in patches:
        boundary.append(f"{name} {{ type patch; }}")
        if kind == "supply":
            area = math.pi * (item.outlet_diameter_m / 2.0) ** 2
            velocity = item.airflow_cfm * 0.00047194745 / area
            u = (item.direction_x * velocity, item.direction_y * velocity,
                 item.direction_z * velocity)
            u_boundary.append(
                f"{name} {{ type fixedValue; value uniform "
                f"({u[0]:.8g} {u[1]:.8g} {u[2]:.8g}); }}")
            t_boundary.append(
                f"{name} {{ type fixedValue; value uniform "
                f"{item.temperature_c + 273.15:.8g}; }}")
            p_boundary.append(f"{name} {{ type zeroGradient; }}")
        else:
            # Enforce the explicitly scheduled return flow on this outlet patch.
            area = math.pi * (item.outlet_diameter_m / 2.0) ** 2
            velocity = item.airflow_cfm * 0.00047194745 / area
            u_boundary.append(
                f"{name} {{ type fixedValue; value uniform (0 0 {velocity:.8g}); }}")
            t_boundary.append(f"{name} {{ type zeroGradient; }}")
            p_boundary.append(f"{name} {{ type zeroGradient; }}")
    for name in ("walls", "floor", "ceiling"):
        boundary.append(f"{name} {{ type wall; }}")
    u_boundary.extend([
        "walls { type noSlip; }", "floor { type noSlip; }",
        "ceiling { type noSlip; }"])
    # Envelope surfaces are adiabatic until explicit construction U-values / heat-flux boundary data are supplied.
    t_boundary.extend([
        "walls { type zeroGradient; }",
        "floor { type zeroGradient; }",
        "ceiling { type zeroGradient; }"])
    p_boundary.extend([
        "walls { type fixedFluxPressure; rho rhok; value uniform 0; }",
        "floor { type fixedFluxPressure; rho rhok; value uniform 0; }",
        "ceiling { type fixedFluxPressure; rho rhok; value uniform 0; }"])
    _write(case / "constant" / "polyMesh" / "boundary.expected",
           "\n".join(boundary))
    _write(case / "0" / "U", _foam_header("volVectorField", "U") +
           "dimensions [0 1 -1 0 0 0 0]; internalField uniform (0 0 0); "
           "boundaryField {\n" + "\n".join(u_boundary) + "\n}\n")
    _write(case / "0" / "T", _foam_header("volScalarField", "T") +
           "dimensions [0 0 0 1 0 0 0]; internalField uniform "
           f"{settings.room_control_temperature_c+273.15:.8g}; boundaryField {{\n" +
           "\n".join(t_boundary) + "\n}\n")
    _write(case / "0" / "p_rgh", _foam_header("volScalarField", "p_rgh") +
           "dimensions [0 2 -2 0 0 0 0]; internalField uniform 0; "
           "boundaryField {\n" + "\n".join(p_boundary) + "\n}\n")
    inlet_flow = sum(item.airflow_cfm * 0.00047194745 for item in inlets)
    inlet_area = sum(math.pi * (item.outlet_diameter_m / 2.0) ** 2
                     for item in inlets)
    mean_inlet_velocity = inlet_flow / inlet_area
    turbulent_k = 1.5 * (settings.turbulence_intensity * mean_inlet_velocity) ** 2
    mean_outlet_diameter = sum(item.outlet_diameter_m for item in inlets) / len(inlets)
    turbulent_length = max(0.001, 0.07 * mean_outlet_diameter)
    turbulent_epsilon = (0.09 ** 0.75) * turbulent_k ** 1.5 / turbulent_length
    for field_name, dimensions, internal, wall_type in (
        ("k", "[0 2 -2 0 0 0 0]", f"{turbulent_k:.8g}", "kqRWallFunction"),
        ("epsilon", "[0 2 -3 0 0 0 0]", f"{turbulent_epsilon:.8g}", "epsilonWallFunction"),
        ("nut", "[0 2 -1 0 0 0 0]", "0", "nutkWallFunction"),
        ("alphat", "[0 2 -1 0 0 0 0]", "0", "alphatJayatillekeWallFunction"),
    ):
        field_boundaries = []
        for name, item, kind in patches:
            patch_type = "fixedValue" if field_name in {"k", "epsilon"} else "calculated"
            field_boundaries.append(
                f"{name} {{ type {patch_type}; value uniform {internal}; }}")
        for name in ("walls", "floor", "ceiling"):
            field_boundaries.append(
                f"{name} {{ type {wall_type}; value uniform {internal}; }}")
        _write(case / "0" / field_name,
               _foam_header("volScalarField", field_name) +
               f"dimensions {dimensions}; internalField uniform {internal}; "
               "boundaryField {\n" + "\n".join(field_boundaries) + "\n}\n")
    _write(case / "constant" / "g", _foam_header("uniformDimensionedVectorField", "g") +
           "dimensions [0 1 -2 0 0 0 0]; value (0 0 -9.81);\n")
    _write(case / "constant" / "transportProperties", _foam_header("dictionary", "transportProperties") +
           "transportModel Newtonian; nu [0 2 -1 0 0 0 0] 1.5e-05; "
           "beta [0 0 0 -1 0 0 0] 0.0033; Pr 0.71; Prt 0.85; TRef [0 0 0 1 0 0 0] "
           f"{settings.room_control_temperature_c+273.15:.8g};\n")
    _write(case / "constant" / "turbulenceProperties", _foam_header("dictionary", "turbulenceProperties") +
           "simulationType RAS; RAS { model kEpsilon; turbulence on; "
           "printCoeffs on; }\n")
    _write(case / "system" / "controlDict", _foam_header("dictionary", "controlDict") +
           "application buoyantBoussinesqSimpleFoam; startFrom startTime; startTime 0; "
           f"stopAt endTime; endTime {settings.end_time}; deltaT 1; "
           f"writeControl timeStep; writeInterval {settings.write_interval}; "
           "purgeWrite 0; writeFormat ascii; writePrecision 8; "
           "runTimeModifiable true;\n")
    _write(case / "system" / "fvSchemes", _foam_header("dictionary", "fvSchemes") +
           "ddtSchemes { default steadyState; } gradSchemes { default Gauss linear; } "
           "divSchemes { default none; div(phi,U) bounded Gauss upwind; "
           "div(phi,T) bounded Gauss upwind; div(phi,k) bounded Gauss upwind; "
           "div(phi,epsilon) bounded Gauss upwind; } "
           "laplacianSchemes { default Gauss linear corrected; } "
           "interpolationSchemes { default linear; } "
           "snGradSchemes { default corrected; }\n")
    _write(case / "system" / "fvSolution", _foam_header("dictionary", "fvSolution") +
           "solvers { p_rgh { solver GAMG; tolerance 1e-7; relTol 0.01; } "
           "U { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-7; relTol 0.1; } "
           "T { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-7; relTol 0.1; } "
           "k { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-7; relTol 0.1; } "
           "epsilon { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-7; relTol 0.1; } "
           "p_rghFinal { $p_rgh; relTol 0; } UFinal { $U; relTol 0; } TFinal { $T; relTol 0; } } "
           "SIMPLE { nNonOrthogonalCorrectors 0; consistent yes; pRefCell 0; pRefValue 0; } "
           "relaxationFactors { fields { p_rgh 0.3; } equations { U 0.7; T 0.7; } }\n")


def run_openfoam(
    geometry: RoomGeometry,
    inlets: tuple[DiffuserInlet, ...],
    returns: tuple[ReturnOutlet, ...],
    settings: CFDSettings,
    output_directory: str | Path,
    *,
    progress: Callable[[str], None] | None = None,
) -> CFDResult:
    """Create Gmsh volume mesh, convert it and run the steady thermal solver."""
    validate_inputs(geometry, inlets, returns, settings)
    gmsh = _which("gmsh")
    gmsh_to_foam = _which("gmshToFoam")
    solver = _which("buoyantBoussinesqSimpleFoam")
    output_root = Path(output_directory).expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    case = output_root / f"room_cfd_{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 1000000:06d}"
    case.mkdir(parents=True, exist_ok=False)
    (case / "system").mkdir(exist_ok=True)
    started = time.monotonic()
    if progress:
        progress("Generating 3-D room mesh with Gmsh")
    geo_path = case / "room_mesh.geo"
    manifest = {
        "room_geometry": geometry.to_dict(),
        "inlets": [asdict(item) for item in inlets],
        "returns": [asdict(item) for item in returns],
        "settings": asdict(settings),
        "solver": "buoyantBoussinesqSimpleFoam",
        "mesh_generator": "Gmsh",
        "units": {"length": "m", "airflow": "CFM", "temperature_input": "degC"},
    }
    _write(case / "room_designer_cfd_manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
    _write(geo_path, _gmsh_geometry(geometry, inlets, returns, settings.mesh_size_m))
    mesh_log = case / "gmsh.log"
    with mesh_log.open("w", encoding="utf-8") as log:
        proc = subprocess.run([gmsh, "-3", str(geo_path), "-format", "msh2",
                               "-o", str(case / "room_mesh.msh")],
                              cwd=case, stdout=log, stderr=subprocess.STDOUT,
                              timeout=900, check=False)
    if proc.returncode:
        raise OpenFOAMError(f"Gmsh mesh generation failed; inspect {mesh_log}.")
    if progress:
        progress("Converting Gmsh mesh to OpenFOAM")
    convert_log = case / "gmshToFoam.log"
    with convert_log.open("w", encoding="utf-8") as log:
        proc = subprocess.run([gmsh_to_foam, str(case / "room_mesh.msh")],
                              cwd=case, stdout=log, stderr=subprocess.STDOUT,
                              timeout=300, check=False)
    if proc.returncode:
        raise OpenFOAMError(f"gmshToFoam failed; inspect {convert_log}.")
    boundary_file = case / "constant" / "polyMesh" / "boundary"
    if not boundary_file.is_file():
        raise OpenFOAMError("gmshToFoam did not create the OpenFOAM boundary file.")
    boundary_text = boundary_file.read_text(encoding="utf-8", errors="replace")
    expected_patches = ([f"supply_{item.diffuser_id}" for item in inlets]
                        + [f"return_{item.return_id}" for item in returns]
                        + ["walls", "floor", "ceiling"])
    missing_patches = [name for name in expected_patches
                       if not re.search(r"(?m)^\s*" + re.escape(name) + r"\s*$", boundary_text)]
    if missing_patches:
        raise OpenFOAMError("Gmsh mesh is missing named physical patches: " + ", ".join(missing_patches))
    # Convert generic Gmsh physical surfaces to OpenFOAM wall patch types.
    wall_boundary = boundary_text
    for wall_name in ("walls", "floor", "ceiling"):
        pattern = r"(?m)(^\s*" + re.escape(wall_name) + r"\s*\{\s*type\s+)patch(\s*;)"
        wall_boundary, count = re.subn(pattern, r"\1wall\2", wall_boundary, count=1)
        if count != 1:
            raise OpenFOAMError(f"Could not convert generated {wall_name} patch to wall type.")
    _write(boundary_file, wall_boundary)
    check_mesh = _which("checkMesh")
    _case_files(case, inlets, returns, settings)
    if progress:
        progress("Validating room mesh with checkMesh")
    mesh_check = subprocess.run(
        [check_mesh, "-allTopology", "-allGeometry"], cwd=case,
        capture_output=True, text=True, timeout=600, check=False)
    _write(case / "checkMesh.log", mesh_check.stdout + mesh_check.stderr)
    mesh_check_output = mesh_check.stdout + mesh_check.stderr
    if (mesh_check.returncode
            or re.search(r"Failed\s+[1-9]\d*\s+mesh checks", mesh_check_output)):
        raise OpenFOAMError("OpenFOAM checkMesh rejected the generated room mesh.")
    if progress:
        progress("Running buoyantBoussinesqSimpleFoam")
    run_log = case / "solver.log"
    with run_log.open("w", encoding="utf-8") as log:
        proc = subprocess.run([solver], cwd=case, stdout=log,
                              stderr=subprocess.STDOUT, timeout=3600, check=False)
    if proc.returncode:
        raise OpenFOAMError(f"OpenFOAM solver failed; inspect {run_log}.")
    residuals = _parse_solver_residuals(run_log)
    required_residuals = {"p_rgh", "T", "Ux", "Uy", "Uz", "k", "epsilon"}
    missing_residuals = sorted(required_residuals - residuals.keys())
    if missing_residuals:
        raise OpenFOAMError(
            "Solver log does not contain final residuals for: "
            + ", ".join(missing_residuals) + ". Results are not accepted.")
    if any(residuals[name] > 1e-4 for name in required_residuals):
        raise OpenFOAMError(
            "Solver residual acceptance threshold (1e-4) was not met. "
            "Inspect solver.log; no field data was imported.")
    if progress:
        progress("Exporting velocity and temperature fields")
    sample_csv = export_occupied_zone_samples(case, geometry)
    if not sample_csv.is_file() or sample_csv.stat().st_size < 100:
        raise OpenFOAMError("Solver finished but no valid field sample CSV was exported.")
    cell_count = _mesh_cell_count(case)
    with sample_csv.open(encoding="utf-8") as sample_handle:
        sample_count = max(0, sum(1 for _ in sample_handle) - 1)
    return CFDResult(str(case), cell_count, "buoyantBoussinesqSimpleFoam",
                     str(sample_csv), sample_count,
                     True, time.monotonic() - started, residuals, {
                         "room_vertices": [list(point) for point in geometry.vertices],
                         "room_height_m": geometry.height_m,
                         "inlets": [asdict(item) for item in inlets],
                         "returns": [asdict(item) for item in returns],
                         "settings": asdict(settings),
                     })


def _parse_solver_residuals(log_path: Path) -> dict[str, float]:
    """Return the last reported final residual for each solved field."""
    pattern = re.compile(
        r"Solving for ([A-Za-z0-9_]+), Initial residual = [^,]+, Final residual = ([0-9.eE+-]+)")
    residuals = {}
    for field_name, value in pattern.findall(
            log_path.read_text(encoding="utf-8", errors="replace")):
        residuals[field_name] = float(value)
    # Vector U is solved component-wise by the SIMPLE solver.
    return residuals


def _mesh_cell_count(case: Path) -> int:
    path = case / "constant" / "polyMesh" / "owner"
    if not path.is_file():
        raise OpenFOAMError("OpenFOAM polyMesh owner file is missing.")
    text = path.read_text(encoding="utf-8", errors="replace")
    import re
    match = re.search(r"\n(\d+)\s*\n\s*\(", text)
    if not match:
        raise OpenFOAMError("Could not determine OpenFOAM mesh cell count.")
    return int(match.group(1))


def export_occupied_zone_samples(case: Path, geometry: RoomGeometry) -> Path:
    """Export cell-center U/T from OpenFOAM using postProcess sampled surfaces.

    The utility writes VTK; a small OpenFOAM functionObject CSV is preferred.
    This method uses the native postProcess sampleDict and refuses missing data.
    """
    post_process = _which("postProcess")
    sample_dict = case / "system" / "sampleDict"
    z_levels = sorted(set((0.1, min(1.1, geometry.height_m - 0.1),
                           min(1.7, geometry.height_m - 0.1))))
    z_levels = [z for z in z_levels if 0 < z < geometry.height_m]
    if not z_levels:
        raise OpenFOAMError("Room height is too small for occupied-zone sampling.")
    points = []
    min_x, max_x, min_y, max_y = geometry.bounding_box
    spacing = max(0.15, min(0.30, math.sqrt(geometry.area_m2) / 12))
    nx = max(2, int((max_x-min_x)/spacing))
    ny = max(2, int((max_y-min_y)/spacing))
    for z in z_levels:
        for ix in range(nx + 1):
            for iy in range(ny + 1):
                x = min_x + (max_x-min_x) * ix / nx
                y = min_y + (max_y-min_y) * iy / ny
                if (geometry.contains_point(x, y)
                        and geometry.distance_to_walls(x, y) >= 0.15):
                    points.append((x,y,z))
    if len(points) < 4:
        raise OpenFOAMError("Occupied-zone sampling grid is insufficient.")
    point_text = "\n".join(f"({x:.7g} {y:.7g} {z:.7g})" for x,y,z in points)
    _write(sample_dict, _foam_header("dictionary", "sampleDict") +
           "interpolationScheme cellPoint; fields (U T); sets (\n"
           "roomDesignerPoints { type cloud; axis xyz; points (\n" +
           point_text + "\n); } );\n")
    times = sorted((p for p in case.iterdir() if p.is_dir() and
                    p.name.replace('.', '', 1).isdigit() and float(p.name) > 0),
                   key=lambda p: float(p.name))
    if not times:
        raise OpenFOAMError("OpenFOAM produced no time directories.")
    proc = subprocess.run([post_process, "-func", "sample", "-latestTime"],
                          cwd=case, capture_output=True, text=True,
                          timeout=300, check=False)
    if proc.returncode:
        raise OpenFOAMError("OpenFOAM field sampling failed: " + proc.stderr[-1500:])
    # OpenFOAM sample output is parsed only when both vector and scalar files exist.
    sample_dir = case / "postProcessing" / "sets"
    latest = max((p for p in sample_dir.glob("*") if p.is_dir()),
                 key=lambda p: p.name, default=None) if sample_dir.exists() else None
    if latest is None:
        raise OpenFOAMError("OpenFOAM did not create sampled field files.")
    u_file = next(latest.glob("*U*"), None)
    t_file = next(latest.glob("*T*"), None)
    if u_file is None or t_file is None:
        raise OpenFOAMError("Sampled U or T field is missing from OpenFOAM output.")
    number_pattern = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?\d*)(?:[eE][-+]?\d+)?")
    velocity_rows = [[float(value) for value in number_pattern.findall(line)]
                     for line in u_file.read_text().splitlines()
                     if line.strip() and not line.lstrip().startswith("#")]
    temp_rows = [[float(value) for value in number_pattern.findall(line)]
                 for line in t_file.read_text().splitlines()
                 if line.strip() and not line.lstrip().startswith("#")]
    if len(velocity_rows) != len(points) or len(temp_rows) != len(points):
        raise OpenFOAMError("OpenFOAM sampled field count does not match requested points.")
    out = case / "room_designer_field_samples.csv"
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["point_id","x_m","y_m","z_m","local_temperature_c",
                         "local_velocity_m_s","occupied_zone"])
        for index, (point, urow, trow) in enumerate(zip(points, velocity_rows,
                                                        temp_rows, strict=True), 1):
            if len(urow) < 6 or len(trow) < 4:
                raise OpenFOAMError("Malformed OpenFOAM sampled U/T row.")
            vector = urow[-3:]
            temp_k = trow[-1]
            writer.writerow([f"CFD-{index:05d}", *point, temp_k-273.15,
                             math.sqrt(sum(v*v for v in vector)), "true"])
    return out
