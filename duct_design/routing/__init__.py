"""Spatial duct routing API."""
from .spatial_router import (
    RouteNode, RouteObstacle, RouteSegment, RoutedSegment,
    RoutingDiagnostic, RoutingError, RoutingOptions,
    SpatialRoutingResult, route_duct_network,
)
from .project_snapshot_adapter import route_project_snapshot
from .cad_package import (
    FittingScheduleEntry, RoutedCadPackage, build_routed_cad_package,
    write_fitting_schedule_csv,
)
from .obstacles import route_obstacles_from_snapshot
from .editing import apply_manual_route_edit
from .engineering import (
    RoutedEngineeringAssessment, assess_routed_network_engineering,
)
from .workflow import ProjectRoutedEngineeringResult, route_and_size_project
from .network_coordinator import (
    NetworkCoordinatorOptions, NetworkRoutingResult, coordinate_duct_network,
)
from .project_adapter import (
    NetworkRoutingDiagnostic, ProjectRoutingResult, RoutedNetwork,
    route_export_networks,
)

__all__ = [
    "RouteNode", "RouteObstacle", "RouteSegment", "RoutedSegment",
    "RoutingDiagnostic", "RoutingError", "RoutingOptions",
    "SpatialRoutingResult", "route_duct_network",
    "NetworkRoutingDiagnostic", "ProjectRoutingResult", "RoutedNetwork",
    "route_export_networks", "route_project_snapshot",
    "NetworkCoordinatorOptions", "NetworkRoutingResult", "coordinate_duct_network",
    "FittingScheduleEntry", "RoutedCadPackage", "build_routed_cad_package",
    "write_fitting_schedule_csv",
    "route_obstacles_from_snapshot", "apply_manual_route_edit",
    "RoutedEngineeringAssessment", "assess_routed_network_engineering",
    "ProjectRoutedEngineeringResult", "route_and_size_project",
]
