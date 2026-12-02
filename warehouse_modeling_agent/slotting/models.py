"""Validated, dependency-free input and result models for slotting."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from typing import Any


def _positive(value: float, label: str, *, zero: bool = False) -> None:
    if not isinstance(value, (int, float)) or not isfinite(value) or (value < 0 if zero else value <= 0):
        raise ValueError(f"{label} must be {'non-negative' if zero else 'positive'} and finite")


@dataclass(frozen=True)
class SKU:
    id: str
    volume: float
    family: str = "default"
    allowed_zones: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.family.strip():
            raise ValueError("SKU id and family must be non-empty")
        _positive(self.volume, "SKU volume")
        if len(set(self.allowed_zones)) != len(self.allowed_zones):
            raise ValueError(f"duplicate allowed zone for SKU {self.id}")


@dataclass(frozen=True)
class Location:
    id: str
    zone: str
    capacity: float
    travel_cost: float

    def __post_init__(self) -> None:
        if not self.id.strip() or not self.zone.strip():
            raise ValueError("location id and zone must be non-empty")
        _positive(self.capacity, "location capacity")
        _positive(self.travel_cost, "location travel cost", zero=True)


@dataclass(frozen=True)
class Demand:
    sku_id: str
    picks_per_day: float
    units_per_pick: float = 1.0

    def __post_init__(self) -> None:
        if not self.sku_id.strip():
            raise ValueError("demand SKU id must be non-empty")
        _positive(self.picks_per_day, "picks_per_day", zero=True)
        _positive(self.units_per_pick, "units_per_pick")


@dataclass(frozen=True)
class Compatibility:
    sku_id: str
    location_id: str
    allowed: bool = True
    reason: str = "incompatible"


@dataclass(frozen=True)
class Penalties:
    travel_weight: float = 1.0
    replenishment_weight: float = 1.0
    replenishment_fixed_cost: float = 1.0
    default_replenishment_interval: float = 1.0

    def __post_init__(self) -> None:
        for key, value in vars(self).items():
            _positive(value, key, zero=True)
        if self.default_replenishment_interval <= 0:
            raise ValueError("default_replenishment_interval must be positive")


@dataclass(frozen=True)
class SlottingInput:
    skus: tuple[SKU, ...]
    locations: tuple[Location, ...]
    demands: tuple[Demand, ...]
    compatibility: tuple[Compatibility, ...] = ()
    replenishment_intervals: tuple[tuple[str, float], ...] = ()
    penalties: Penalties = Penalties()

    def __post_init__(self) -> None:
        sku_ids = [s.id for s in self.skus]
        loc_ids = [l.id for l in self.locations]
        demand_ids = [d.sku_id for d in self.demands]
        if len(set(sku_ids)) != len(sku_ids) or len(set(loc_ids)) != len(loc_ids):
            raise ValueError("SKU and location ids must be unique")
        if len(set(demand_ids)) != len(demand_ids):
            raise ValueError("each SKU must have exactly one demand record")
        if set(demand_ids) != set(sku_ids):
            raise ValueError("demand records must cover every SKU exactly once")
        if not self.skus:
            raise ValueError("at least one SKU is required")
        if not self.locations:
            raise ValueError("at least one location is required")
        sku_set, loc_set = set(sku_ids), set(loc_ids)
        compat_keys: set[tuple[str, str]] = set()
        for entry in self.compatibility:
            key = (entry.sku_id, entry.location_id)
            if entry.sku_id not in sku_set or entry.location_id not in loc_set:
                raise ValueError(f"compatibility references unknown SKU/location: {key}")
            if key in compat_keys:
                raise ValueError(f"duplicate compatibility entry: {key}")
            compat_keys.add(key)
        for sku in self.skus:
            if not set(sku.allowed_zones).issubset({loc.zone for loc in self.locations}):
                raise ValueError(f"SKU {sku.id} allows an unknown zone")
        interval_skus: set[str] = set()
        for sku_id, interval in self.replenishment_intervals:
            if sku_id not in sku_set or sku_id in interval_skus:
                raise ValueError(f"invalid or duplicate replenishment interval for {sku_id}")
            _positive(interval, "replenishment interval")
            interval_skus.add(sku_id)

    def to_dict(self) -> dict[str, Any]:
        from dataclasses import asdict
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> SlottingInput:
        if value.get("version") != 1:
            raise ValueError("input version must be 1")
        return cls(
            skus=tuple(SKU(**dict(x, allowed_zones=tuple(x.get("allowed_zones", ())))) for x in value["skus"]),
            locations=tuple(Location(**x) for x in value["locations"]),
            demands=tuple(Demand(**x) for x in value["demands"]),
            compatibility=tuple(Compatibility(**x) for x in value.get("compatibility", ())),
            replenishment_intervals=tuple((str(x["sku_id"]), x["days"]) for x in value.get("replenishment_intervals", ())),
            penalties=Penalties(**value.get("penalties", {})),
        )


@dataclass(frozen=True)
class Assignment:
    sku_id: str
    location_id: str
    objective_delta: float
    reason: str
