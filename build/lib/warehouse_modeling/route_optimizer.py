"""Deterministic multi-order wave planning on weighted warehouse graphs."""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from typing import Literal, TypedDict


@dataclass(frozen=True)
class Location:
    """A pick node with its aisle coordinates for sweep routing."""

    id: str
    aisle: str
    position: float = 0.0


@dataclass(frozen=True)
class Depot:
    id: str


@dataclass(frozen=True)
class Edge:
    """A directed traversal edge. Restricted edges are retained but unusable."""

    source: str
    target: str
    cost: float
    restricted: bool = False


@dataclass(frozen=True)
class Order:
    """An order's pick locations and cart load.

    ``precedes`` lists order IDs that must be completed before this order can
    be picked. Orders may share a wave when capacity permits.
    """

    id: str
    picks: tuple[str, ...]
    units: int = 1
    precedes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Wave:
    order_ids: tuple[str, ...]
    picks: tuple[str, ...]
    units: int


class RouteCostBreakdown(TypedDict):
    """Auditable route travel components and the count of unique pick nodes."""

    outbound: float
    between_picks: float
    return_to_depot: float
    travel: float
    pick_locations: int


@dataclass(frozen=True)
class PickEvent:
    """One order's service event at a pick location."""

    order_id: str
    location_id: str


@dataclass(frozen=True)
class RoutePlan:
    waves: tuple[Wave, ...]
    # Full graph traversal from depot through the picks and back to depot.
    routes: tuple[tuple[str, ...], ...]
    travel_costs: tuple[float, ...]
    # Numeric components: outbound, between_picks, return_to_depot, travel,
    # and the pick_locations count. See _route for the accounting contract.
    cost_breakdowns: tuple[RouteCostBreakdown, ...]
    heuristic: str
    infeasibility: tuple[str, ...] = ()
    # Pick service events, in precedence-valid order. A location can appear
    # multiple times when multiple order lines require a pick there.
    pick_stops: tuple[tuple[str, ...], ...] = ()
    # Order-to-location assignments for every pick service event.
    pick_events: tuple[tuple[PickEvent, ...], ...] = ()

    @property
    def total_cost(self) -> float:
        return sum(self.travel_costs)


class WarehouseGraph:
    """Directed warehouse graph with deterministic shortest-path routing."""

    def __init__(
        self,
        depots: tuple[Depot, ...],
        locations: tuple[Location, ...],
        edges: tuple[Edge, ...],
    ) -> None:
        self.depots = tuple(depots)
        self.locations = tuple(locations)
        self.edges = tuple(edges)
        if not self.depots:
            raise ValueError("at least one depot is required")
        nodes = [depot.id for depot in self.depots] + [location.id for location in self.locations]
        if any(not node_id.strip() for node_id in nodes):
            raise ValueError("depot and location IDs must be non-empty")
        if len(set(nodes)) != len(nodes):
            raise ValueError("depot and location IDs must be unique")
        if any(not location.aisle.strip() for location in self.locations):
            raise ValueError("location aisle IDs must be non-empty")
        if any(not math.isfinite(location.position) for location in self.locations):
            raise ValueError("location positions must be finite")

        self.aisles = {location.id: location.aisle for location in self.locations}
        self.positions = {location.id: location.position for location in self.locations}
        self.nodes = set(nodes)
        self.adjacency: dict[str, list[tuple[str, float]]] = {node_id: [] for node_id in nodes}
        for edge in self.edges:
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
        """Return the lowest-cost path, breaking equal-cost ties by node IDs."""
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
                if neighbor in best:
                    continue
                next_cost = cost + weight
                if math.isfinite(next_cost):
                    heapq.heappush(queue, (next_cost, path + (neighbor,), neighbor))
        self._paths[key] = None
        return None


def _precedence_order(orders: tuple[Order, ...]) -> tuple[Order, ...] | None:
    order_ids = {order.id for order in orders}
    if len(order_ids) != len(orders) or any(not order_id for order_id in order_ids):
        return None
    dependencies = {order.id: set(order.precedes) for order in orders}
    if any(order_id in required for order_id, required in dependencies.items()):
        return None
    if any(not required <= order_ids for required in dependencies.values()):
        return None

    by_id = {order.id: order for order in orders}
    remaining = set(order_ids)
    result: list[Order] = []
    while remaining:
        ready = sorted(
            order_id
            for order_id in remaining
            if not dependencies[order_id].intersection(remaining)
        )
        if not ready:
            return None
        result.extend(by_id[order_id] for order_id in ready)
        remaining.difference_update(ready)
    return tuple(result)


def _fits(order: Order, wave: list[Order], capacity: int, max_wave_orders: int | None) -> bool:
    return (
        sum(item.units for item in wave) + order.units <= capacity
        and (max_wave_orders is None or len(wave) < max_wave_orders)
    )


def _assign_waves(
    ordered: tuple[Order, ...],
    capacity: int,
    max_wave_orders: int | None,
    max_waves: int | None,
) -> list[list[Order]] | None:
    """Pack orders deterministically, searching alternatives at a wave limit."""
    greedy_waves: list[list[Order]] = []
    greedy_index: dict[str, int] = {}
    for order in ordered:
        earliest = max((greedy_index[required] for required in order.precedes), default=0)
        eligible = [
            (index, wave)
            for index, wave in enumerate(greedy_waves)
            if index >= earliest and _fits(order, wave, capacity, max_wave_orders)
        ]
        if eligible:
            index, wave = min(
                eligible,
                key=lambda candidate: (
                    sum(item.units for item in candidate[1]),
                    tuple(item.id for item in candidate[1]),
                ),
            )
            wave.append(order)
            greedy_index[order.id] = index
        else:
            greedy_waves.append([order])
            greedy_index[order.id] = len(greedy_waves) - 1

    if max_waves is None or len(greedy_waves) <= max_waves:
        return greedy_waves

    # Greedy placement can use too many waves even when another packing fits.
    # Search assignments in topological order, only opening the next wave so
    # equivalent permutations of empty wave labels are never explored.
    waves: list[list[Order]] = []
    wave_index: dict[str, int] = {}
    failed_states: set[tuple[object, ...]] = set()

    def search(index: int) -> bool:
        if index == len(ordered):
            return True

        remaining_orders = ordered[index:]
        remaining_units = sum(order.units for order in remaining_orders)
        if sum(sum(order.units for order in wave) for wave in waves) + remaining_units > max_waves * capacity:
            return False
        if max_wave_orders is not None and (
            sum(len(wave) for wave in waves) + len(remaining_orders)
            > max_waves * max_wave_orders
        ):
            return False

        needed_dependencies = {
            required
            for order in remaining_orders
            for required in order.precedes
            if required in wave_index
        }
        state = (
            index,
            tuple((sum(order.units for order in wave), len(wave)) for wave in waves),
            tuple((required, wave_index[required]) for required in sorted(needed_dependencies)),
        )
        if state in failed_states:
            return False

        order = ordered[index]
        earliest = max((wave_index[required] for required in order.precedes), default=0)
        for candidate_index in range(earliest, len(waves)):
            wave = waves[candidate_index]
            if not _fits(order, wave, capacity, max_wave_orders):
                continue
            wave.append(order)
            wave_index[order.id] = candidate_index
            if search(index + 1):
                return True
            wave.pop()
            del wave_index[order.id]

        if len(waves) < max_waves:
            wave_index[order.id] = len(waves)
            waves.append([order])
            if search(index + 1):
                return True
            waves.pop()
            del wave_index[order.id]
        failed_states.add(state)
        return False

    if search(0):
        return waves
    return None


def _waves(
    orders: tuple[Order, ...],
    capacity: int,
    max_wave_orders: int | None,
    max_waves: int | None,
) -> tuple[tuple[Wave, ...], tuple[str, ...]]:
    if isinstance(capacity, bool) or not isinstance(capacity, int):
        raise TypeError("capacity must be an integer")
    if capacity <= 0:
        raise ValueError("capacity must be positive")
    if max_wave_orders is not None and (
        isinstance(max_wave_orders, bool) or not isinstance(max_wave_orders, int)
    ):
        raise TypeError("max_wave_orders must be an integer")
    if max_wave_orders is not None and max_wave_orders <= 0:
        raise ValueError("max_wave_orders must be positive")

    errors: list[str] = []
    if any(
        isinstance(order.units, bool)
        or not isinstance(order.units, int)
        or order.units <= 0
        for order in orders
    ):
        errors.append("order units must be positive integers")
    ordered = _precedence_order(orders)
    if ordered is None:
        errors.append("order IDs must be unique and precedence references must be valid and acyclic")
    if any(
        isinstance(order.units, int) and order.units > capacity for order in orders
    ):
        errors.append("an order exceeds cart capacity and cannot be split")
    if errors:
        return (), tuple(errors)

    assigned = _assign_waves(ordered, capacity, max_wave_orders, max_waves)
    if assigned is None:
        greedy = _assign_waves(ordered, capacity, max_wave_orders, None)
        required = len(greedy) if greedy is not None else 0
        return (), (
            (
                f"wave constraints require {required} waves in the deterministic packing, "
                f"exceeding max_waves={max_waves}; no packing fits the configured limit"
            ),
        )

    waves = tuple(
        Wave(
            tuple(order.id for order in wave),
            tuple(pick for order in wave for pick in order.picks),
            sum(order.units for order in wave),
        )
        for wave in assigned
    )
    return waves, ()


def _route(
    graph: WarehouseGraph,
    depot: str,
    orders: tuple[Order, ...],
    heuristic: Literal["aisle_sweep", "nearest_neighbor"],
) -> tuple[
    tuple[str, ...],
    tuple[str, ...],
    tuple[PickEvent, ...],
    RouteCostBreakdown,
] | None:
    """Build a route and account for the depot, pick-to-pick, and return legs."""
    if any(pick not in graph.aisles for order in orders for pick in order.picks):
        return None

    order_ids = {order.id for order in orders}
    # Dependencies assigned to earlier waves are already satisfied here.
    dependencies = {
        order.id: set(order.precedes).intersection(order_ids) for order in orders
    }
    remaining = {order.id: list(order.picks) for order in orders}
    completed: set[str] = set()
    stops: list[str] = []
    events: list[PickEvent] = []
    traversals: list[tuple[float, tuple[str, ...]]] = []
    current = depot

    while len(completed) < len(orders):
        completed.update(
            order_id
            for order_id, picks in remaining.items()
            if not picks and dependencies[order_id] <= completed
        )
        candidates = [
            (order_id, pick)
            for order_id, picks in remaining.items()
            if dependencies[order_id] <= completed
            for pick in picks
        ]
        if not candidates:
            if len(completed) == len(orders):
                break
            return None

        if heuristic == "aisle_sweep":
            choices = [
                (candidate, path)
                for candidate in candidates
                if (path := graph.shortest_path(current, candidate[1])) is not None
            ]
            if not choices:
                return None
            (order_id, target), path = min(
                choices,
                key=lambda choice: (
                    graph.aisles[choice[0][1]],
                    graph.positions[choice[0][1]],
                    choice[0][1],
                    choice[0][0],
                ),
            )
        else:
            choices = [
                (path[0], target, order_id, path)
                for order_id, target in candidates
                if (path := graph.shortest_path(current, target)) is not None
            ]
            if not choices:
                return None
            _, target, order_id, path = min(choices)

        remaining[order_id].remove(target)
        stops.append(target)
        events.append(PickEvent(order_id, target))
        traversals.append(path)
        current = target

    return_path = graph.shortest_path(current, depot)
    if return_path is None:
        return None
    traversals.append(return_path)

    route = [depot]
    for _, path in traversals:
        route.extend(path[1:])
    leg_costs = [path_cost for path_cost, _ in traversals]
    if stops:
        outbound = leg_costs[0]
        between_picks = sum(leg_costs[1:-1])
        return_to_depot = leg_costs[-1]
    else:
        outbound = between_picks = return_to_depot = 0.0
    travel = outbound + between_picks + return_to_depot
    breakdown: RouteCostBreakdown = {
        "outbound": outbound,
        "between_picks": between_picks,
        "return_to_depot": return_to_depot,
        "travel": travel,
        "pick_locations": len(set(stops)),
    }
    return tuple(route), tuple(stops), tuple(events), breakdown


def optimize_orders(
    graph: WarehouseGraph,
    depot: str,
    orders: tuple[Order, ...],
    capacity: int,
    *,
    max_wave_orders: int | None = None,
    max_waves: int | None = None,
    heuristic: Literal["aisle_sweep", "nearest_neighbor"] = "aisle_sweep",
) -> RoutePlan:
    """Batch feasible orders and route each wave using a deterministic heuristic.

    ``routes`` list every traversed graph node. ``pick_stops`` lists pick
    service events, including repeated locations when separate order lines
    require them. Cost breakdowns partition travel into the depot-to-first-pick
    leg, pick-to-pick legs, and final return to depot. ``travel`` is their sum.
    """
    if heuristic not in {"aisle_sweep", "nearest_neighbor"}:
        raise ValueError("heuristic must be aisle_sweep or nearest_neighbor")
    if depot not in {item.id for item in graph.depots}:
        raise ValueError("depot is not declared in the graph")
    if max_waves is not None and (
        isinstance(max_waves, bool) or not isinstance(max_waves, int)
    ):
        raise TypeError("max_waves must be an integer")
    if max_waves is not None and max_waves <= 0:
        raise ValueError("max_waves must be positive")

    unknown_picks = sorted(
        {pick for order in orders for pick in order.picks if pick not in graph.aisles}
    )
    if unknown_picks:
        return RoutePlan(
            (), (), (), (), heuristic,
            (f"orders reference unknown pick locations: {', '.join(unknown_picks)}",),
        )

    waves, errors = _waves(orders, capacity, max_wave_orders, max_waves)
    if errors:
        return RoutePlan((), (), (), (), heuristic, errors)

    routes: list[tuple[str, ...]] = []
    stops_by_wave: list[tuple[str, ...]] = []
    events_by_wave: list[tuple[PickEvent, ...]] = []
    costs: list[float] = []
    breakdowns: list[RouteCostBreakdown] = []
    by_id = {order.id: order for order in orders}
    for wave in waves:
        wave_orders = tuple(by_id[order_id] for order_id in wave.order_ids)
        result = _route(graph, depot, wave_orders, heuristic)
        if result is None:
            return RoutePlan(
                (), (), (), (), heuristic,
                (f"wave {','.join(wave.order_ids)} contains a pick or return path disconnected from depot {depot}",),
            )
        route, stops, events, breakdown = result
        routes.append(route)
        stops_by_wave.append(stops)
        events_by_wave.append(events)
        costs.append(breakdown["travel"])
        breakdowns.append(breakdown)

    return RoutePlan(
        waves,
        tuple(routes),
        tuple(costs),
        tuple(breakdowns),
        heuristic,
        pick_stops=tuple(stops_by_wave),
        pick_events=tuple(events_by_wave),
    )
