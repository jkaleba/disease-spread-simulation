"""Historical snapshot store + CSV exporter."""

from __future__ import annotations

import csv
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from simulation.events import ActiveEvent
    from simulation.models import Region


class HistoryTracker:
    """Stores one entry per simulation tick (max 300) for each region."""

    MAX = 300

    def __init__(self) -> None:
        # region_key → deque of (day, population_m) tuples
        self._pops: dict[str, deque[tuple[int, float]]] = {}
        self._youth: dict[str, deque[tuple[int, float]]] = {}
        # global series
        self._world_pop:  deque[tuple[int, float]] = deque(maxlen=self.MAX)
        self._flow_vol:   deque[tuple[int, float]] = deque(maxlen=self.MAX)
        self._seir_I:     deque[tuple[int, float]] = deque(maxlen=self.MAX)
        self._reff:       deque[tuple[int, float]] = deque(maxlen=self.MAX)
        # full snapshots for CSV export: (day, {rk: (pop, yr, infectious_m)}, [(rk, ek)])
        self._snaps: deque[tuple[int, dict, list]] = deque(maxlen=self.MAX)

    def record(
        self,
        day: int,
        regions: dict[str, Region],
        active_events: list[ActiveEvent],
        *,
        flow_volume: float = 0.0,
    ) -> None:
        pop_map: dict[str, tuple[float, float, float]] = {}
        total_pop = 0.0
        total_infectious = 0.0
        for rk, r in regions.items():
            if rk not in self._pops:
                self._pops[rk] = deque(maxlen=self.MAX)
                self._youth[rk] = deque(maxlen=self.MAX)
            self._pops[rk].append((day, r.population_m))
            self._youth[rk].append((day, r.youth_ratio))
            pop_map[rk] = (r.population_m, r.youth_ratio, r.infectious_m)
            total_pop += r.population_m
            total_infectious += r.infectious_m
        # Global effective reproduction number (I-weighted across regions)
        total_I = sum(r.infectious_m for r in regions.values())
        if total_I > 0:
            reff = sum(
                r.r0 * (r.susceptible_m / r.population_m) * r.infectious_m
                for r in regions.values()
                if r.population_m > 0
            ) / total_I
        else:
            reff = sum(
                r.r0 * (r.susceptible_m / r.population_m)
                for r in regions.values()
                if r.population_m > 0
            ) / max(1, len(regions))
        self._world_pop.append((day, total_pop))
        self._flow_vol.append((day, flow_volume))
        self._seir_I.append((day, total_infectious))
        self._reff.append((day, round(reff, 3)))
        event_list = [(ev.region_key, ev.event_type.key) for ev in active_events]
        self._snaps.append((day, pop_map, event_list))

    def population_series(self, region_key: str) -> list[tuple[int, float]]:
        """Return (day, population_m) pairs for the given region."""
        return list(self._pops.get(region_key, []))

    def world_population_series(self) -> list[tuple[int, float]]:
        """Return (day, total_world_population_m) pairs."""
        return list(self._world_pop)

    def flow_volume_series(self) -> list[tuple[int, float]]:
        """Return (day, total_migrants_moved_m) pairs per tick."""
        return list(self._flow_vol)

    def seir_infectious_series(self) -> list[tuple[int, float]]:
        """Return (day, total_world_infectious_m) pairs per tick."""
        return list(self._seir_I)

    def reff_series(self) -> list[tuple[int, float]]:
        """Return (day, global_R_eff) pairs per tick."""
        return list(self._reff)

    def current_reff(self) -> float:
        """Most recent global effective reproduction number."""
        return self._reff[-1][1] if self._reff else 0.0

    def export_csv(self, path: Path, regions: dict[str, Region]) -> None:
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow([
                "day", "region", "population_m", "youth_ratio",
                "infectious_m", "infectious_pct", "active_events",
            ])
            for day, pop_map, evts in self._snaps:
                for rk, entry in pop_map.items():
                    pop, yr = entry[0], entry[1]
                    inf = entry[2] if len(entry) > 2 else 0.0
                    inf_pct = inf / pop * 100 if pop > 0 else 0.0
                    name = regions[rk].name if rk in regions else rk
                    ev_str = ";".join(ek for (erk, ek) in evts if erk == rk)
                    w.writerow([day, name, f"{pop:.2f}", f"{yr:.3f}",
                                f"{inf:.3f}", f"{inf_pct:.4f}", ev_str])
