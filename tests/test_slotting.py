import unittest

from warehouse_modeling import Affinity, Demand, Location, PlanningInput, SKU, plan_slotting



class SlottingTests(unittest.TestCase):
    def test_deterministic_capacity_compatibility_and_objective(self):
        data = PlanningInput(
            skus=(SKU("A", 1, frozenset({"cold"})), SKU("B"), SKU("C")),
            locations=(Location("far", 1, 10, frozenset({"cold", "ambient"})), Location("near", 1, 1, frozenset({"ambient"}))),
            demand=(Demand("A", 10), Demand("B", 8), Demand("C", 1)),
            affinities=(Affinity("B", "C", 3),),
            incompatibilities=frozenset({frozenset({"B", "C"})}),
            baseline=(("A", "far"), ("B", "far"), ("C", "near")),
        )
        first = plan_slotting(data)
        self.assertEqual(first, plan_slotting(data))
        placed = {item["sku_id"]: item["location_id"] for item in first["placements"]}
        self.assertEqual(placed["A"], "far")
        self.assertEqual(placed["B"], "near")
        self.assertTrue(first["improved"])
        self.assertEqual(first["unplaced"][0]["sku_id"], "C")

    def test_infeasible_sku_is_explained(self):
        result = plan_slotting(PlanningInput((SKU("A", 2),), (Location("small", 1, 0),)))
        self.assertEqual(result["unplaced"][0]["sku_id"], "A")
        self.assertIn("capacity", result["unplaced"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
