from warehouse_modeling import Depot, Edge, Location, Order, WarehouseGraph, optimize_orders


def layout():
    nodes = (Location("a", "1", 1), Location("b", "1", 2), Location("c", "2", 1), Location("d", "3", 1))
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
        actual = sum(min(w for n, w in graph.adjacency[a] if n == b) for a, b in zip(route, route[1:]))
        assert actual == cost


def test_restrictions_disconnect_and_capacity_failure_are_explained():
    graph = WarehouseGraph((Depot("depot"),), (Location("isolated", "x"),), (Edge("depot", "isolated", 1, True),))
    disconnected = optimize_orders(graph, "depot", (Order("o", ("isolated",)),), 2)
    assert disconnected.infeasibility and "disconnected" in disconnected.infeasibility[0]
    too_large = optimize_orders(layout(), "depot", (Order("large", ("a",), 4),), 3)
    assert "exceeds cart capacity" in too_large.infeasibility[0]


def test_heuristics_are_deterministic_and_auditable():
    graph = WarehouseGraph(
        (Depot("depot"),),
        (Location("near", "2"), Location("far", "1")),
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
    assert "missing or cyclic" in cyclic.infeasibility[0]
