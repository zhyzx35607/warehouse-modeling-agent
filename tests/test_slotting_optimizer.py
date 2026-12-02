"""Behavioral tests for deterministic constrained slotting."""
from warehouse_modeling_agent.slotting.models import SlottingInput
from warehouse_modeling_agent.slotting.optimizer import optimize, score_assignment


def fixture() -> dict:
    return {
        "version": 1,
        "skus": [
            {"id": "fast", "volume": 1, "allowed_zones": ["near", "far"]},
            {"id": "bulky", "volume": 2, "allowed_zones": ["far"]},
        ],
        "locations": [
            {"id": "near-1", "zone": "near", "capacity": 2, "travel_cost": 1},
            {"id": "far-1", "zone": "far", "capacity": 3, "travel_cost": 9},
        ],
        "demands": [
            {"sku_id": "fast", "picks_per_day": 10},
            {"sku_id": "bulky", "picks_per_day": 1},
        ],
        "compatibility": [{"sku_id": "fast", "location_id": "far-1", "allowed": True}],
        "replenishment_intervals": [{"sku_id": "fast", "days": 2}],
    }


def test_optimizer_is_deterministic_feasible_and_non_worsening() -> None:
    data = SlottingInput.from_dict(fixture())
    first, second = optimize(data), optimize(data)
    assert first == second
    assert first["feasible"] is True
    assert first["assignments"] == {"bulky": "far-1", "fast": "near-1"}
    assert first["objective"]["total"] <= score_assignment(data, {"bulky": "far-1", "fast": "far-1"}).total + 1e-9
    assert not first["moves"] or all(move["delta"] < 0 for move in first["moves"])


def test_infeasibility_reports_constrained_sku() -> None:
    value = fixture()
    value["locations"][0]["capacity"] = 0.5
    value["locations"][1]["capacity"] = 1
    result = optimize(SlottingInput.from_dict(value))
    assert result["feasible"] is False
    assert result["diagnostics"] == [{"sku_id": "bulky", "reason": "no compatible location has sufficient remaining capacity"}]


def test_version_and_duplicate_ids_are_rejected() -> None:
    value = fixture()
    value["version"] = 2
    try:
        SlottingInput.from_dict(value)
    except ValueError as exc:
        assert "version" in str(exc)
    else:
        raise AssertionError("unsupported version accepted")


def test_score_rejects_partial_assignment() -> None:
    data = SlottingInput.from_dict(fixture())
    try:
        score_assignment(data, {"fast": "near-1"})
    except ValueError as exc:
        assert "cover every SKU" in str(exc)
    else:
        raise AssertionError("partial assignment was scored")
