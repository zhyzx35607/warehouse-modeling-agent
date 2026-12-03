from itertools import pairwise

from warehouse_modeling import Depot, Edge, Order, WarehouseGraph, optimize_orders
from warehouse_modeling.route_optimizer import Location as PickLocation


def layout():
    nodes = (PickLocation("a", "1", 1), PickLocation("b", "1", 2), PickLocation("c", "2", 1), PickLocation("d", "3", 1))
    edges = (
        Edge("depot", "a", 1), Edge("a", "depot", 1),
        Edge("a", "b", 1), Edge("b", "a", 1),
        Edge("b", "c", 1), Edge("c", "b", 1),
        Edge("c", "d", 1), Edge("d", "c", 1),
        Edge("depot", "d", 8), Edge("d", "depot", 8),
        Edge("depot", "c", 4), Edge("c", "depot", 4),
        Edge("a", "d", 2), Edge("d", "a", 2), Edge("depot", "b", 1), Edge("b", "depot", 1), Edge("depot", "d", 8), Edge("d", "depot", 8),
    )
    return WarehouseGraph((Depot("depot"),), nodes, edges)


def test_capacity_batching_and_routes_cover_picks_once():
    graph = layout()
    orders = (Order("o1", ("a", "b"), 2), Order("o2", ("c",), 2), Order("o3", ("d",), 1))
    plan = optimize_orders(graph, "depot", orders, 3, heuristic="nearest_neighbor")
    assert len(plan.waves) == 2
    assert sorted(p for wave in plan.waves for p in wave.picks) == ["a", "b", "c", "d"]
    assert all(w.units <= 3 for w in plan.waves)
    for route, cost in zip(plan.routes, plan.travel_costs):
        actual = sum(
            min(weight for neighbor, weight in graph.adjacency[source] if neighbor == target)
            for source, target in pairwise(route)
        )
        assert actual == cost
    for wave, events in zip(plan.waves, plan.pick_events):
        expected = sorted(
            (order.id, pick)
            for order in orders
            if order.id in wave.order_ids
            for pick in order.picks
        )
        assert sorted((event.order_id, event.location_id) for event in events) == expected


def test_restrictions_disconnect_and_capacity_failure_are_explained():
    graph = WarehouseGraph((Depot("depot"),), (PickLocation("isolated", "x"),), (Edge("depot", "isolated", 1, True),))
    disconnected = optimize_orders(graph, "depot", (Order("o", ("isolated",)),), 2)
    assert disconnected.infeasibility and "disconnected" in disconnected.infeasibility[0]
    too_large = optimize_orders(layout(), "depot", (Order("large", ("a",), 4),), 3)
    assert "exceeds cart capacity" in too_large.infeasibility[0]


def test_heuristics_are_deterministic_and_auditable():
    graph = WarehouseGraph(
        (Depot("depot"),),
        (PickLocation("near", "2"), PickLocation("far", "1")),
        (Edge("depot", "near", 1), Edge("near", "depot", 1),
         Edge("depot", "far", 5), Edge("far", "depot", 5),
         Edge("near", "far", 10), Edge("far", "near", 10)),
    )
    orders = (Order("o", ("near", "far")),)
    sweep = optimize_orders(graph, "depot", orders, 5, heuristic="aisle_sweep")
    nearest = optimize_orders(graph, "depot", orders, 5, heuristic="nearest_neighbor")
    assert sweep == optimize_orders(graph, "depot", orders, 5, heuristic="aisle_sweep")
    assert sweep.routes != nearest.routes
    assert all(item["travel"] == cost for item, cost in zip(sweep.cost_breakdowns, sweep.travel_costs))


def test_precedence_orders_waves_and_sequences_picks():
    orders = (Order("second", ("b",), precedes=("first",)), Order("first", ("a",)))
    plan = optimize_orders(layout(), "depot", orders, 3)
    assert plan.waves[0].order_ids == ("first", "second")
    assert plan.waves[0].picks == ("a", "b")
    assert plan.routes[0].index("a") < plan.routes[0].index("b")

    separated = optimize_orders(layout(), "depot", orders, 3, max_wave_orders=1)
    assert [wave.order_ids for wave in separated.waves] == [("first",), ("second",)]


def test_precedence_infeasibility_is_explained():
    orders = (Order("first", ("a",), precedes=("second",)), Order("second", ("b",)))
    plan = optimize_orders(layout(), "depot", orders, 3, max_wave_orders=1, max_waves=1)
    assert not plan.waves
    assert "require 2 waves" in plan.infeasibility[0]


def test_unknown_pick_and_self_precedence_are_explained():
    unknown = optimize_orders(layout(), "depot", (Order("o", ("missing",)),), 2)
    assert "unknown pick locations: missing" in unknown.infeasibility[0]

    cyclic = optimize_orders(layout(), "depot", (Order("o", ("a",), precedes=("o",)),), 2)
    assert "acyclic" in cyclic.infeasibility[0]


def test_cost_breakdown_matches_independent_shortest_path_calculation():
    graph = WarehouseGraph(
        (Depot("depot"),),
        (PickLocation("p1", "1"), PickLocation("p2", "2"),
         PickLocation("x", "transit"), PickLocation("y", "transit"),
         PickLocation("z", "transit")),
        (Edge("depot", "x", 2), Edge("x", "p1", 3), Edge("depot", "p1", 10),
         Edge("p1", "y", 1), Edge("y", "p2", 5), Edge("p1", "p2", 20),
         Edge("p2", "z", 1), Edge("z", "depot", 3), Edge("p2", "depot", 9),
         Edge("depot", "p2", 7)),
    )
    plan = optimize_orders(graph, "depot", (Order("o", ("p1", "p2")),), 2,
                           heuristic="nearest_neighbor")

    # Floyd-Warshall supplies an independent path-cost oracle. The route's
    # requested stops are p1 then p2, with non-pick locations used in transit.
    nodes = tuple(graph.nodes)
    distances = {(left, right): (0 if left == right else float("inf"))
                 for left in nodes for right in nodes}
    for edge in graph.edges:
        if not edge.restricted:
            distances[edge.source, edge.target] = min(
                distances[edge.source, edge.target], edge.cost
            )
    for middle in nodes:
        for left in nodes:
            for right in nodes:
                distances[left, right] = min(
                    distances[left, right],
                    distances[left, middle] + distances[middle, right],
                )

    stops = list(plan.pick_stops[0])
    expected_legs = [distances["depot", stops[0]],
                     distances[stops[0], stops[1]],
                     distances[stops[-1], "depot"]]
    breakdown = plan.cost_breakdowns[0]
    assert stops == ["p1", "p2"]
    assert breakdown["outbound"] == expected_legs[0] == 5
    assert breakdown["between_picks"] == expected_legs[1] == 6
    assert breakdown["return_to_depot"] == expected_legs[2] == 4
    assert breakdown["travel"] == sum(expected_legs) == plan.travel_costs[0] == 15
    assert breakdown["pick_locations"] == 2

    route_edges = [
        min(edge.cost for edge in graph.edges
            if not edge.restricted and edge.source == source and edge.target == target)
        for source, target in pairwise(plan.routes[0])
    ]
    assert sum(route_edges) == plan.travel_costs[0]


def test_max_waves_reassigns_orders_instead_of_rejecting_feasible_packing():
    orders = (
        Order("a-small", ("a",), 1),
        Order("b-small", ("b",), 1),
        Order("c-large", ("c",), 4),
        Order("d-large", ("d",), 4),
    )
    plan = optimize_orders(layout(), "depot", orders, 5, max_waves=2)

    assert not plan.infeasibility
    assert len(plan.waves) == 2
    assert sorted(order_id for wave in plan.waves for order_id in wave.order_ids) == [
        "a-small", "b-small", "c-large", "d-large"
    ]
    assert all(wave.units <= 5 for wave in plan.waves)


def test_repeated_pick_location_keeps_each_order_line_and_counts_one_location():
    graph = WarehouseGraph(
        (Depot("depot"),),
        (PickLocation("a", "1"),),
        (Edge("depot", "a", 2), Edge("a", "depot", 2)),
    )
    plan = optimize_orders(
        graph, "depot", (Order("o1", ("a",)), Order("o2", ("a",))), 2
    )

    assert plan.waves[0].picks == ("a", "a")
    assert plan.pick_stops == (("a", "a"),)
    assert [(event.order_id, event.location_id) for event in plan.pick_events[0]] == [
        ("o1", "a"), ("o2", "a")
    ]
    assert plan.routes == (("depot", "a", "depot"),)
    assert plan.cost_breakdowns[0]["pick_locations"] == 1
    assert plan.travel_costs == (4,)
