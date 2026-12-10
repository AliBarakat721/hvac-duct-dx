"""Cross-network occupied-envelope validation for routed duct systems."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Sequence

from shapely.geometry import LineString


@dataclass(frozen=True)
class InterNetworkCollision:
    first_network_id: str
    first_segment_id: str
    second_network_id: str
    second_segment_id: str
    overlap_area_m2: float


def find_inter_network_collisions(
    networks: Sequence[object],
    *,
    clearance_m: float,
) -> tuple[InterNetworkCollision, ...]:
    """Find width-envelope overlap between distinct P4 networks.

    Separate P4 networks have no shared topological junction contract, so any
    positive-area overlap between their occupied plan envelopes is reported.
    This detects conflicts; it does not reroute either network.
    """
    if isinstance(clearance_m, bool) or not isinstance(clearance_m, (int, float)):
        raise TypeError("clearance_m must be a finite non-negative number.")
    if not isfinite(clearance_m) or clearance_m < 0:
        raise ValueError("clearance_m must be a finite non-negative number.")
    collisions: list[InterNetworkCollision] = []
    for index, first_network in enumerate(networks):
        for second_network in networks[index + 1:]:
            if first_network.network_id == second_network.network_id:
                continue
            for first in first_network.routes:
                first_envelope = LineString(first.points_m).buffer(
                    first.required_width_m / 2.0 + clearance_m,
                    cap_style="flat",
                    join_style="mitre",
                )
                for second in second_network.routes:
                    second_envelope = LineString(second.points_m).buffer(
                        second.required_width_m / 2.0 + clearance_m,
                        cap_style="flat",
                        join_style="mitre",
                    )
                    overlap_area = first_envelope.intersection(second_envelope).area
                    if overlap_area > 1e-8:
                        collisions.append(InterNetworkCollision(
                            first_network.network_id,
                            first.segment_id,
                            second_network.network_id,
                            second.segment_id,
                            float(overlap_area),
                        ))
    return tuple(sorted(
        collisions,
        key=lambda item: (
            item.first_network_id, item.first_segment_id,
            item.second_network_id, item.second_segment_id,
        ),
    ))


__all__ = ["InterNetworkCollision", "find_inter_network_collisions"]
