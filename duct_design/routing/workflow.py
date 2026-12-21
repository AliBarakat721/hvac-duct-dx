"""Iterative project-level route, resize, and clearance-validation workflow."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from math import isclose

from duct_design.engine import DuctDesignOptions
from integration.project_cad_export import ProjectCadExportSnapshot
from duct_design.routing.engineering import (
    RoutedEngineeringAssessment,
    assess_routed_network_engineering,
)
from duct_design.routing.project_adapter import ProjectRoutingResult
from duct_design.routing.project_snapshot_adapter import route_project_snapshot
from duct_design.routing.spatial_router import RouteObstacle, RoutingOptions


@dataclass(frozen=True)
class ProjectRoutedEngineeringResult:
    """Converged route/size result; pressure acceptance remains separately gated."""

    routing: ProjectRoutingResult
    assessments: tuple[tuple[str, RoutedEngineeringAssessment], ...]
    iterations: int
    diagnostics: tuple[str, ...] = ()

    @property
    def is_complete(self) -> bool:
        return (
            self.routing.is_complete
            and bool(self.assessments)
            and all(
                assessment.is_valid
                and assessment.duct_dimensions_reselected
                and assessment.route_clearance_revalidated
                for _, assessment in self.assessments
            )
        )

    @property
    def pressure_budget_complete(self) -> bool:
        return bool(self.assessments) and all(
            assessment.pressure_budget_complete for _, assessment in self.assessments
        )

    @property
    def is_final_design(self) -> bool:
        return self.is_complete and self.pressure_budget_complete and all(
            assessment.is_final_design for _, assessment in self.assessments
        )


def route_and_size_project(
    *,
    snapshot: ProjectCadExportSnapshot,
    obstacles: tuple[RouteObstacle, ...] = (),
    routing_options: RoutingOptions = RoutingOptions(),
    design_options: DuctDesignOptions = DuctDesignOptions(),
    fitting_loss_selections: Mapping[str, Mapping[str, tuple[float, str, str]]] | None = None,
    max_iterations: int = 4,
) -> ProjectRoutedEngineeringResult:
    """Iterate route-dependent section sizing until widths and routes agree.

    Each iteration calculates downstream segment demand, sizes each section
    using its actual routed centerline length, and re-routes using selected
    widths. The result is accepted only when the route's occupied width equals
    the newly selected width and all coordinated collision checks pass.

    Legacy aggregate fitting-K metadata is validated for diagnostics only; it
    cannot complete the P6 pressure gate because it does not carry typed,
    per-fitting ReferenceVelocity and geometry. Final fitting losses and the
    complete fan-system pressure budget must be calculated through the P4
    typed-fitting/fan-pressure workflow. No missing coefficient or boundary
    condition is inferred.
    """
    if not isinstance(snapshot, ProjectCadExportSnapshot):
        raise TypeError("snapshot must be a ProjectCadExportSnapshot.")
    if isinstance(max_iterations, bool) or not isinstance(max_iterations, int) or max_iterations < 1:
        raise ValueError("max_iterations must be a positive integer.")
    if not isinstance(design_options, DuctDesignOptions):
        raise TypeError("design_options must be a DuctDesignOptions instance.")
    if fitting_loss_selections is not None:
        if not isinstance(fitting_loss_selections, Mapping):
            raise TypeError("fitting_loss_selections must map network IDs to segment evidence mappings.")
        unknown_networks = set(fitting_loss_selections) - {
            item.network_id for item in snapshot.networks
        }
        if unknown_networks:
            raise ValueError(f"Fitting loss evidence references unknown networks: {sorted(unknown_networks)}.")
        if any(not isinstance(value, Mapping) for value in fitting_loss_selections.values()):
            raise TypeError("Each network fitting loss selection must be a segment evidence mapping.")

    routing = route_project_snapshot(
        snapshot=snapshot, obstacles=obstacles, options=routing_options,
    )
    latest_assessments: tuple[tuple[str, RoutedEngineeringAssessment], ...] = ()
    for iteration in range(1, max_iterations + 1):
        if not routing.is_complete:
            return ProjectRoutedEngineeringResult(
                routing, latest_assessments, iteration,
                ("Routing is incomplete; sizing cannot be accepted against incomplete geometry.",),
            )

        routed_by_id = {item.network_id: item for item in routing.networks}
        assessment_rows: list[tuple[str, RoutedEngineeringAssessment]] = []
        overrides: dict[tuple[str, str], float] = {}
        dimensions_available = True
        for network in snapshot.networks:
            routed = routed_by_id[network.network_id]
            assessment = assess_routed_network_engineering(
                snapshot=snapshot,
                network=network,
                routed=routed,
                options=design_options,
                fitting_loss_selections=(
                    fitting_loss_selections.get(network.network_id)
                    if fitting_loss_selections is not None else None
                ),
            )
            assessment_rows.append((network.network_id, assessment))
            if (
                assessment.network_result is None
                or not assessment.is_valid
                or not assessment.duct_dimensions_reselected
            ):
                dimensions_available = False
                continue
            for segment_id, width_in, _height_in in assessment.selected_dimensions_in:
                overrides[(network.network_id, segment_id)] = width_in
        latest_assessments = tuple(assessment_rows)
        if not dimensions_available or len(overrides) != sum(
            len(item.segments) for item in snapshot.networks
        ):
            return ProjectRoutedEngineeringResult(
                routing, latest_assessments, iteration,
                ("Not every P4 segment received a valid calculated-flow duct size.",),
            )

        width_mismatches = []
        for network in routing.networks:
            for route in network.routes:
                selected_width_m = overrides[(network.network_id, route.segment_id)] * 0.0254
                if not isclose(
                    route.required_width_m, selected_width_m, rel_tol=1e-9, abs_tol=1e-9
                ):
                    width_mismatches.append((network.network_id, route.segment_id))

        if not width_mismatches:
            accepted = tuple(
                (
                    network_id,
                    replace(
                        assessment,
                        route_clearance_revalidated=True,
                        diagnostics=tuple(
                            item for item in assessment.diagnostics
                            if "routed again" not in item
                        ),
                    ),
                )
                for network_id, assessment in latest_assessments
            )
            pressure_complete = bool(accepted) and all(
                assessment.pressure_budget_complete for _, assessment in accepted
            )
            fan_adequate = pressure_complete and all(
                assessment.fan_static_adequate for _, assessment in accepted
            )
            if fan_adequate:
                completion_note = "Route sizing and clearance converged; pressure budget and fan-static acceptance passed."
            elif pressure_complete:
                completion_note = "Route sizing and clearance converged; pressure budget is complete but fan static is inadequate."
            else:
                completion_note = (
                    "Route sizing and clearance converged; P6 cannot accept pressure from aggregate K. "
                    "Resolve typed per-fitting ReferenceVelocity/geometry, terminal losses, and fan "
                    "boundary through the P4 system-pressure calculation."
                )
            return ProjectRoutedEngineeringResult(
                routing, accepted, iteration, (completion_note,),
            )

        if iteration == max_iterations:
            return ProjectRoutedEngineeringResult(
                routing, latest_assessments, iteration,
                ("Route-dependent duct sizing did not converge within the configured iteration limit.",),
            )

        routing = route_project_snapshot(
            snapshot=snapshot, obstacles=obstacles, options=routing_options,
            segment_width_overrides_in=overrides,
        )

    raise AssertionError("Unreachable route-and-size workflow state.")


__all__ = ["ProjectRoutedEngineeringResult", "route_and_size_project"]
