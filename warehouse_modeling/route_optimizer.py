"""Deterministic multi-order wave planning on weighted warehouse graphs."""

from __future__ import annotations

from dataclasses import dataclass
import heapq
import math
from typing import Literal


@dataclass(frozen=True)
class Location:
    id: str
    aisle: str
    position: float = 0.0


@dataclass(frozen=True)
class Depot:
    id: str


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    cost: float
    restricted: bool = False


@dataclass(frozen=True)
class Order:
    id: str
    picks: tuple[str, ...]
    units: int = 1
    precedes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Wave:
    order_ids: tuple[str, ...]
    picks: tuple[str, ...]
    units: int


@dataclass(frozen=True)
class RoutePlan:
    waves: tuple[Wave, ...]
    routes: tuple[tuple[str, ...], ...]
    travel_costs: tuple[float, ...]
    cost_breakdowns: tuple[dict[str, float], ...]
    heuristic: str
    infeasibility: tuple[str, ...] = ()

    @property
    def total_cost(self) -> float:
        return sum(self.travel_costs)


class WarehouseGraph:
    def __init__(self, depots: tuple[Depot, ...], locations: tuple[Location, ...], edges: tuple[Edge, ...]):
        self.depots = depots
        self.locations = locations
        self.edges = edges
        if not depots:
            raise ValueError("at least one depot is required")
        nodes = [d.id for d in depots] + [p.id for p in locations]
        if len(set(nodes)) != len(nodes):
            raise ValueError("depot and location IDs must be unique")
        self.aisles = {p.id: p.aisle for p in locations}
        self.positions = {p.id: p.position for p in locations}
        self.nodes = set(nodes)
        self.adjacency: dict[str, list[tuple[str, float]]] = {n: [] for n in nodes}
        for edge in edges:
            if edge.source not in self.nodes or edge.target not in self.nodes:
                raise ValueError("edge references an unknown node")
            if not math.isfinite(edge.cost) or edge.cost < 0:
                raise ValueError("edge costs must be finite and non-negative")
            if not edge.restricted:
                self.adjacency[edge.source].append((edge.target, edge.cost))
        for neighbors in self.adjacency.values():
            neighbors.sort()
        self._paths: dict[tuple[str, str], tuple[float, tuple[str, ...]] | None] = {}

    def shortest_path(self, source: str, target: str) -> tuple[float, tuple[str, ...]] | None:
        key = (source, target)
        if key in self._paths:
            return self._paths[key]
        if source not in self.nodes or target not in self.nodes:
            raise ValueError("route endpoint is unknown")
        queue: list[tuple[float, tuple[str, ...], str]] = [(0.0, (source,), source)]
        best: dict[str, tuple[float, tuple[str, ...]]] = {}
        while queue:
            cost, path, node = heapq.heappop(queue)
            if node in best:
                continue
            best[node] = (cost, path)
            if node == target:
                self._paths[key] = (cost, path)
                return self._paths[key]
            for neighbor, weight in self.adjacency[node]:
                if neighbor not in best:
                    heapq.heappush(queue, (cost + weight, path + (neighbor,), neighbor))
        self._paths[key] = None
        return None


def _precedence_valid(orders: tuple[Order, ...]) -> bool:
    ids = {o.id for o in orders}
    before = {o.id: set(o.precedes) for o in orders}
    if any(order_id in dependencies for order_id, dependencies in before.items()):
        return False
    if any(not required <= ids for required in before.values()):
        return False
    remaining = {key: set(value) for key, value in before.items()}
    while remaining:
        ready = {key for key, deps in remaining.items() if not deps.intersection(remaining)}
        if not ready:
            return False
        for key in ready:
            del remaining[key]
    return True


def _waves(orders: tuple[Order, ...], capacity: int, max_wave_orders: int | None, max_waves: int | None) -> tuple[tuple[Wave, ...], tuple[str, ...]]:
    if capacity <= 0:
        raise ValueError("capacity must be positive")
    if max_wave_orders is not None and max_wave_orders <= 0:
        raise ValueError("max_wave_orders must be positive")
    ids = [o.id for o in orders]
    errors: list[str] = []
    if len(ids) != len(set(ids)):
        errors.append("order IDs must be unique")
    if any(o.units <= 0 for o in orders):
        errors.append("order units must be positive")
    if not _precedence_valid(orders):
        errors.append("order precedence references are missing or cyclic")
    if any(o.units > capacity for o in orders):
        errors.append("an order exceeds cart capacity and cannot be split")
    if errors:
        return (), tuple(errors)
    # Deterministic topological order: predecessors are assigned before successors.
    by_id = {o.id: o for o in orders}
    remaining = set(ids)
    ordered: list[Order] = []
    while remaining:
        ready = sorted((key for key in remaining if not (set(by_id[key].precedes) & remaining)))
        ordered.extend(by_id[key] for key in ready)
        remaining.difference_update(ready)
    bins: list[list[Order]] = []
    wave_index: dict[str, int] = {}
    for order in ordered:
        earliest = max((wave_index[pre] for pre in order.precedes), default=0)
        eligible = [b for i, b in enumerate(bins) if i >= earliest and sum(o.units for o in b) + order.units <= capacity and (max_wave_orders is None or len(b) < max_wave_orders)]
        if eligible:
            chosen = min(eligible, key=lambda b: (sum(o.units for o in b), tuple(o.id for o in b)))
            chosen.append(order)
            wave_index[order.id] = bins.index(chosen)
        else:
            bins.append([order])
            wave_index[order.id] = len(bins) - 1
    waves = tuple(Wave(tuple(o.id for o in b), tuple(p for o in b for p in o.picks), sum(o.units for o in b)) for b in bins)
    if max_waves is not None and len(waves) > max_waves:
        return (), (f"capacity and wave-order limits require {len(waves)} waves, exceeding max_waves={max_waves}",)
    return waves, ()


def _route(graph: WarehouseGraph, depot: str, picks: tuple[str, ...], heuristic: str, order_groups: tuple[tuple[str, ...], ...] | None = None) -> tuple[tuple[str, ...], dict[str, float]] | None:
    required = set(picks)
    if any(pick not in graph.aisles for pick in required):
        return None
    if order_groups:
        # Order precedence is represented by group order. Each order's picks
        # are routed as a block so a successor is never picked first.
        stops = []
        current = depot
        for group in order_groups:
            remaining = set(group)
            while remaining:
                if heuristic == "aisle_sweep":
                    target = min(remaining, key=lambda node: (graph.aisles[node], graph.positions[node], node))
                else:
                    choices = [(path[0], node) for node in remaining if (path := graph.shortest_path(current, node)) is not None]
                    if not choices:
                        return None
                    _, target = min(choices)
                stops.append(target)
                remaining.remove(target)
                current = target
    elif heuristic == "nearest_neighbor":
        stops: list[str] = []
        current = depot
        remaining = set(required)
        while remaining:
            choices = [(path[0], node) for node in remaining if (path := graph.shortest_path(current, node)) is not None]
            if not choices:
                return None
            _, target = min(choices)
            stops.append(target)
            remaining.remove(target)
            current = target
    else:
        stops = sorted(required, key=lambda node: (graph.aisles[node], graph.positions[node], node))
    sequence = [depot]
    total = 0.0
    current = depot
    for target in [*stops, depot]:
        path = graph.shortest_path(current, target)
        if path is None:
            return None
        total += path[0]
        sequence.extend(path[1][1:])
        current = target
    return tuple(sequence), {"travel": total, "pick_locations": float(len(required)), "deadhead": total}


def optimize_orders(graph: WarehouseGraph, depot: str, orders: tuple[Order, ...], capacity: int, *, max_wave_orders: int | None = None, max_waves: int | None = None, heuristic: Literal["aisle_sweep", "nearest_neighbor"] = "aisle_sweep") -> RoutePlan:
    """Batch orders and route each feasible wave using the selected deterministic heuristic."""
    if heuristic not in {"aisle_sweep", "nearest_neighbor"}:
        raise ValueError("heuristic must be aisle_sweep or nearest_neighbor")
    if depot not in {item.id for item in graph.depots}:
        raise ValueError("depot is not declared in the graph")
    if max_waves is not None and max_waves <= 0:
        raise ValueError("max_waves must be positive")
    unknown_picks = sorted({pick for order in orders for pick in order.picks if pick not in graph.aisles})
    if unknown_picks:
        return RoutePlan((), (), (), (), heuristic, (f"orders reference unknown pick locations: {', '.join(unknown_picks)}",))
    waves, errors = _waves(orders, capacity, max_wave_orders, max_waves)
    if errors:
        return RoutePlan((), (), (), (), heuristic, errors)
    routes: list[tuple[str, ...]] = []
    costs: list[float] = []
    breakdowns: list[dict[str, float]] = []
    for wave in waves:
        by_id = {order.id: order for order in orders}
        result = _route(graph, depot, wave.picks, heuristic, tuple(by_id[order_id].picks for order_id in wave.order_ids))
        if result is None:
            return RoutePlan((), (), (), (), heuristic, (f"wave {','.join(wave.order_ids)} contains a pick location disconnected from depot {depot}",))
        route, breakdown = result
        routes.append(route)
        costs.append(breakdown["travel"])
        breakdowns.append(breakdown)
    return RoutePlan(waves, tuple(routes), tuple(costs), tuple(breakdowns), heuristic)
