"""Deterministic demand-aware SKU-to-location slotting heuristic."""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class SKU:
    id: str
    units: float = 1.0
    compatibility: frozenset[str] = frozenset()
    replenishment_rate: float = 0.0

    def __post_init__(self) -> None:
        if not self.id.strip() or not math.isfinite(self.units) or self.units <= 0:
            raise ValueError("SKU id must be non-empty and units must be positive and finite")
        if not math.isfinite(self.replenishment_rate) or self.replenishment_rate < 0:
            raise ValueError("replenishment_rate must be non-negative and finite")


@dataclass(frozen=True)
class Location:
    id: str
    capacity: float
    travel: float
    compatibility: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.id.strip() or not math.isfinite(self.capacity) or self.capacity <= 0:
            raise ValueError("location id and positive finite capacity are required")
        if not math.isfinite(self.travel) or self.travel < 0:
            raise ValueError("travel must be non-negative and finite")


@dataclass(frozen=True)
class Demand:
    sku_id: str
    frequency: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.frequency) or self.frequency < 0:
            raise ValueError("demand frequency must be non-negative and finite")


@dataclass(frozen=True)
class Affinity:
    sku_a: str
    sku_b: str
    weight: float

    def __post_init__(self) -> None:
        if self.sku_a == self.sku_b or not math.isfinite(self.weight) or self.weight < 0:
            raise ValueError("affinity requires distinct SKUs and a non-negative finite weight")


@dataclass(frozen=True)
class PlanningInput:
    skus: tuple[SKU, ...]
    locations: tuple[Location, ...]
    demand: tuple[Demand, ...] = ()
    affinities: tuple[Affinity, ...] = ()
    incompatibilities: frozenset[frozenset[str]] = frozenset()
    baseline: tuple[tuple[str, str], ...] = ()
    pick_weight: float = 1.0
    affinity_weight: float = 1.0
    replenishment_weight: float = 1.0

    def __post_init__(self) -> None:
        sku_ids = [sku.id for sku in self.skus]
        loc_ids = [loc.id for loc in self.locations]
        if len(set(sku_ids)) != len(sku_ids) or len(set(loc_ids)) != len(loc_ids):
            raise ValueError("SKU and location ids must be unique")
        known = set(sku_ids)
        if any(d.sku_id not in known for d in self.demand):
            raise ValueError("demand references an unknown SKU")
        if any(a.sku_a not in known or a.sku_b not in known for a in self.affinities):
            raise ValueError("affinity references an unknown SKU")
        if any(len(pair) != 2 or not pair <= known for pair in self.incompatibilities):
            raise ValueError("incompatibility must reference two known SKUs")
        if any(s not in known or l not in set(loc_ids) for s, l in self.baseline):
            raise ValueError("baseline references an unknown SKU or location")
        if len({s for s, _ in self.baseline}) != len(self.baseline):
            raise ValueError("baseline may assign each SKU at most once")
        if any(not math.isfinite(w) or w < 0 for w in (self.pick_weight, self.affinity_weight, self.replenishment_weight)):
            raise ValueError("objective weights must be non-negative and finite")


@dataclass(frozen=True)
class Placement:
    sku_id: str
    location_id: str
    reason: str


def _score(data: PlanningInput, assignments: dict[str, str]) -> dict[str, float]:
    demand = {item.sku_id: item.frequency for item in data.demand}
    locations = {item.id: item for item in data.locations}
    travel = sum(demand.get(sku, 0.0) * locations[loc].travel for sku, loc in assignments.items())
    affinity = sum(a.weight for a in data.affinities if a.sku_a in assignments and a.sku_b in assignments and assignments[a.sku_a] == assignments[a.sku_b])
    replenishment = sum(next(s.replenishment_rate for s in data.skus if s.id == sku) * demand.get(sku, 0.0) for sku in assignments)
    total = data.pick_weight * travel - data.affinity_weight * affinity + data.replenishment_weight * replenishment
    return {"weighted_travel": travel, "affinity_co_location": affinity, "replenishment_burden": replenishment, "objective": total}


def plan_slotting(data: PlanningInput) -> dict[str, Any]:
    """Assign SKUs greedily by demand and affinity with hard capacity/compatibility constraints."""
    demand = {item.sku_id: item.frequency for item in data.demand}
    skus = sorted(data.skus, key=lambda s: (-demand.get(s.id, 0), -s.replenishment_rate, s.id))
    locations = sorted(data.locations, key=lambda l: (l.travel, l.id))
    capacities = {l.id: l.capacity for l in data.locations}
    assigned: dict[str, str] = {}
    occupants: dict[str, list[str]] = {l.id: [] for l in data.locations}
    unplaced: list[dict[str, str]] = []
    reasons: dict[str, str] = {}
    forbidden = {frozenset(pair) for pair in data.incompatibilities}
    for sku in skus:
        choices = []
        for loc in locations:
            if capacities[loc.id] < sku.units:
                continue
            if sku.compatibility and not sku.compatibility.intersection(loc.compatibility):
                continue
            if any(frozenset((sku.id, other)) in forbidden for other in occupants[loc.id]):
                continue
            colocated = sum(a.weight for a in data.affinities if sku.id in (a.sku_a, a.sku_b) and (a.sku_b if a.sku_a == sku.id else a.sku_a) in occupants[loc.id])
            cost = data.pick_weight * demand.get(sku.id, 0) * loc.travel + data.replenishment_weight * demand.get(sku.id, 0) * sku.replenishment_rate - data.affinity_weight * colocated
            choices.append((cost, loc.travel, loc.id, loc))
        if not choices:
            unplaced.append({"sku_id": sku.id, "reason": "no location satisfies remaining capacity and compatibility constraints"})
            continue
        _, _, _, location = min(choices)
        assigned[sku.id] = location.id
        occupants[location.id].append(sku.id)
        capacities[location.id] -= sku.units
        reasons[sku.id] = f"lowest incremental weighted cost; demand frequency {demand.get(sku.id, 0):g}, travel {location.travel:g}"
    baseline = dict(data.baseline)
    before = _score(data, baseline)
    after = _score(data, assigned)
    return {"placements": [asdict(Placement(sku, loc, reasons[sku])) for sku, loc in sorted(assigned.items())], "unplaced": unplaced, "before": before, "after": after, "improved": after["objective"] < before["objective"]}


def _input(raw: dict[str, Any]) -> PlanningInput:
    return PlanningInput(
        skus=tuple(SKU(x["id"], x.get("units", 1), frozenset(x.get("compatibility", [])), x.get("replenishment_rate", 0)) for x in raw["skus"]),
        locations=tuple(Location(x["id"], x["capacity"], x["travel"], frozenset(x.get("compatibility", []))) for x in raw["locations"]),
        demand=tuple(Demand(x["sku_id"], x["frequency"]) for x in raw.get("demand", [])),
        affinities=tuple(Affinity(x["sku_a"], x["sku_b"], x["weight"]) for x in raw.get("affinities", [])),
        incompatibilities=frozenset(frozenset(pair) for pair in raw.get("incompatibilities", [])),
        baseline=tuple((x["sku_id"], x["location_id"]) for x in raw.get("baseline", [])),
        pick_weight=raw.get("pick_weight", 1), affinity_weight=raw.get("affinity_weight", 1), replenishment_weight=raw.get("replenishment_weight", 1),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="JSON planning input file, or - for stdin")
    args = parser.parse_args()
    import sys
    with open(args.input, encoding="utf-8") if args.input != "-" else sys.stdin as source:
        print(json.dumps(plan_slotting(_input(json.load(source))), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
