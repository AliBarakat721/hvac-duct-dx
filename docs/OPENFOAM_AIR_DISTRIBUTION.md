# OpenFOAM Air Distribution Workflow

## Native dependencies

The Python package does not bundle CFD software. Install a supported OpenFOAM
distribution and Gmsh on the workstation, then launch Duct DX from a shell where
the OpenFOAM environment has been sourced. The following commands must resolve
in `PATH`:

- `gmsh`
- `gmshToFoam`
- `checkMesh`
- `buoyantBoussinesqSimpleFoam`
- `postProcess`

The Room Designer action **Generate Room Mesh & Run OpenFOAM CFD** checks for
these tools and reports missing dependencies. The solver runs in a worker thread
so the Qt interface remains responsive.

## Room Designer workflow

1. Close and validate the room polygon.
2. Place all supply diffusers and return grilles; resolve stale placements.
3. Open **Air Distribution Assessment → Generate Room Mesh & Run OpenFOAM CFD**.
4. Review the airflow for every diffuser and return, outlet diameter, supply and
   room temperatures, and target mesh size. These are explicit editable inputs.
5. Choose a case output directory and run the solver.
6. Inspect `gmsh.log`, `gmshToFoam.log`, `checkMesh.log`, and `solver.log`
   in the generated case directory.
7. Close the solver dialog to import the validated occupied-zone CSV into Room
   Designer. The existing ADPI implementation then evaluates the field.
8. Room Designer also reports the maximum vertical temperature gradient only where samples are vertically paired at the same plan coordinates; otherwise it remains NOT EVALUATED.
9. Use **View CFD Velocity / Temperature Samples** to inspect the 3-D sample
   cloud. It displays sampled cell-interpolated points; it does not invent a
   continuous contour between samples.

## Boundary-condition basis

- Supply diffuser: fixed velocity inlet computed from the entered CFM and
  circular effective outlet diameter; direction vector is entered in X/Y with
  full X/Y/Z vector with a downward component; fixed supply temperature. Each diffuser is currently represented by one uniform vector, not a multi-way radial / swirl discharge profile.
- Return grille: fixed upward outlet velocity computed from entered return CFM
  and effective outlet diameter; pressure is zero-gradient at the outlet.
- Room envelope: no-slip walls, flux-consistent kinematic pressure boundary, and adiabatic temperature boundary.
- Turbulence: steady RANS k-epsilon with OpenFOAM wall functions.
- Gravity: vertical downward, Boussinesq buoyancy; pressure and turbulent thermal diffusivity fields use the solver's kinematic units.

The target mesh size must provide at least three cells across the smallest terminal effective diameter. Supply and return flow totals must balance within 0.5%. Circular outlet footprints
must remain inside the room ceiling and must not overlap. The mesh is generated
from the actual closed room polygon extruded to the Room Designer ceiling height;
the diffuser and return footprints are separate named ceiling patches.

## Engineering limitations — not for design approval

This first integration is a single-zone preliminary CFD path. It does not yet
model room sensible heat sources, people/equipment loads, envelope U-values,
solar gains, window/door leakage, diffuser-specific manufacturer discharge
profiles, swirl/induction, return grille pressure-loss curves, or adjacent-room
transfer. The current circular outlet footprint is an explicit user-supplied
effective-area approximation, not a manufacturer's certified free area.
The steady k-epsilon model is not a substitute for validation against
manufacturer data or field measurements.

OpenFOAM binary compatibility and Gmsh physical-patch conversion depend on the
installed distribution. The generated case must pass `checkMesh`, residual
review, and a project-specific validation study before its results are used
for engineering decisions. ADPI is calculated from imported occupied-zone
samples and is not, by itself, proof of Standard 55 compliance.
