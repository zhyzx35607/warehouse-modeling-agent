"""Deterministic greedy construction and explainable improving local search."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .models import SlottingInput


@dataclass(frozen=True)
class Score:
    travel: float
    replenishment: float
    penalties: float

    @property
    def total(self) -> float:
        return self.travel + self.replenishment + self.penalties


def _tables(data: SlottingInput) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[tuple[str, str], bool], dict[str, float]]:
    skus = {s.id: s for s in data.skus}
    locations = {l.id: l for l in data.locations}
    demands = {d.sku_id: d for d in data.demands}
    allowed = {(c.sku_id, c.location_id): c.allowed for c in data.compatibility}
    intervals = dict(data.replenishment_intervals)
    return skus, locations, demands, allowed, intervals


def _compatible(data: SlottingInput, sku_id: str, loc_id: str, used: dict[str, float]) -> bool:
    skus, locations, _, explicit, _ = _tables(data)
    sku, loc = skus[sku_id], locations[loc_id]
    return (used.get(loc_id, 0.0) + sku.volume <= loc.capacity + 1e-9
            and (not sku.allowed_zones or loc.zone in sku.allowed_zones)
            and explicit.get((sku_id, loc_id), True))


def score_assignment(data: SlottingInput, assignment: dict[str, str]) -> Score:
    skus, locations, demands, _, intervals = _tables(data)
    penalties = data.penalties
    if set(assignment) != set(skus):
        missing = sorted(set(skus) - set(assignment))
        extra = sorted(set(assignment) - set(skus))
        raise ValueError(f"assignment must cover every SKU exactly once (missing={missing}, extra={extra})")
    travel = replenishment = violation_penalty = 0.0
    used: dict[str, float] = {}
    for sku_id, loc_id in assignment.items():
        if sku_id not in skus or loc_id not in locations:
            raise ValueError(f"assignment contains unknown SKU or location: {sku_id}={loc_id}")
        sku, loc, demand = skus[sku_id], locations[loc_id], demands[sku_id]
        travel += demand.picks_per_day * loc.travel_cost * penalties.travel_weight
        rate = demand.picks_per_day * demand.units_per_pick
        replenishment += rate / intervals.get(sku_id, penalties.default_replenishment_interval) * penalties.replenishment_fixed_cost * penalties.replenishment_weight
        used[loc_id] = used.get(loc_id, 0.0) + sku.volume
    if not _is_feasible(data, assignment):
        violation_penalty = 1e12
    return Score(travel, replenishment, violation_penalty)


def optimize(data: SlottingInput) -> dict[str, Any]:
    """Build a feasible assignment then apply best-improvement relocations/swaps."""
    _, locations, demands, _, intervals = _tables(data)
    # Scarce, high-volume SKUs are placed first; tie breaks are stable by ID.
    candidate_counts = {s.id: sum(_compatible(data, s.id, l.id, {}) for l in data.locations) for s in data.skus}
    ordered = sorted(data.skus, key=lambda s: (candidate_counts[s.id], -s.volume, s.id))
    assignment: dict[str, str] = {}
    used: dict[str, float] = {}
    diagnostics: list[dict[str, str]] = []
    for sku in ordered:
        demand = demands[sku.id]
        interval = intervals.get(sku.id, data.penalties.default_replenishment_interval)
        rate = demand.picks_per_day * demand.units_per_pick / interval
        candidates = [loc for loc in data.locations if _compatible(data, sku.id, loc.id, used)]
        if not candidates:
            reason = "no compatible location has sufficient remaining capacity"
            diagnostics.append({"sku_id": sku.id, "reason": reason})
            continue
        loc = min(candidates, key=lambda x: (demand.picks_per_day * x.travel_cost * data.penalties.travel_weight + rate * data.penalties.replenishment_weight * data.penalties.replenishment_fixed_cost, x.id))
        assignment[sku.id] = loc.id
        used[loc.id] = used.get(loc.id, 0.0) + sku.volume

    if diagnostics:
        return {"feasible": False, "assignments": assignment, "objective": None, "moves": [], "diagnostics": diagnostics}

    moves: list[dict[str, Any]] = []
    current = score_assignment(data, assignment)
    # Finite assignment space; only strict improvements accepted, deterministic tie order.
    while True:
        best_delta, best_move = -1e-10, None
        for sku_id in sorted(assignment):
            old_loc = assignment[sku_id]
            for loc_id in sorted(locations):
                if loc_id == old_loc:
                    continue
                trial = dict(assignment)
                trial[sku_id] = loc_id
                if not _is_feasible(data, trial):
                    continue
                score = score_assignment(data, trial)
                delta = score.total - current.total
                if delta < best_delta:
                    best_delta, best_move = delta, ("relocate", sku_id, old_loc, loc_id, score)
        ids = sorted(assignment)
        for ix, first in enumerate(ids):
            for second in ids[ix + 1:]:
                if assignment[first] == assignment[second]:
                    continue
                trial = dict(assignment)
                trial[first], trial[second] = trial[second], trial[first]
                if not _is_feasible(data, trial):
                    continue
                score = score_assignment(data, trial)
                delta = score.total - current.total
                if delta < best_delta:
                    best_delta, best_move = delta, ("swap", first, second, "", score)
        if best_move is None:
            break
        kind, first, old, new, score = best_move
        before = current
        if kind == "relocate":
            assignment[first] = new
            detail: dict[str, Any] = {"kind": kind, "sku_id": first, "from": old, "to": new}
        else:
            second = old
            assignment[first], assignment[second] = assignment[second], assignment[first]
            detail = {"kind": kind, "sku_ids": [first, second], "locations": [assignment[first], assignment[second]]}
        detail.update({"delta": score.total - before.total, "reason": "reduces weighted pick travel without increasing replenishment burden", "before": asdict(before), "after": asdict(score)})
        moves.append(detail)
        current = score

    return {"feasible": True, "assignments": dict(sorted(assignment.items())), "objective": {**asdict(current), "total": current.total}, "moves": moves, "diagnostics": []}


def _is_feasible(data: SlottingInput, assignment: dict[str, str]) -> bool:
    skus, locations, _, explicit, _ = _tables(data)
    if set(assignment) != set(skus):
        return False
    used: dict[str, float] = {}
    for sku_id, loc_id in assignment.items():
        if loc_id not in locations:
            return False
        sku, loc = skus[sku_id], locations[loc_id]
        if sku.allowed_zones and loc.zone not in sku.allowed_zones:
            return False
        if not explicit.get((sku_id, loc_id), True):
            return False
        used[loc_id] = used.get(loc_id, 0.0) + sku.volume
        if used[loc_id] > loc.capacity + 1e-9:
            return False
    return True
