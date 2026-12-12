"""Mesa integration layer for the disease spread simulation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mesa import Agent, Model
from mesa.datacollection import DataCollector

from simulation.engine import SimulationEngine


def _init_agent_base(agent: Agent, model: Model, region_key: str) -> None:
    """Support both Mesa 2.x and 3.x agent constructor signatures."""
    try:
        Agent.__init__(agent, model)  # type: ignore[misc]
    except TypeError:
        Agent.__init__(agent, region_key, model)  # type: ignore[misc]


class RegionAgent(Agent):
    """Thin Mesa agent wrapper exposing one macroregion from the core engine."""

    def __init__(self, model: Model, region_key: str) -> None:
        _init_agent_base(self, model, region_key)
        self.region_key = region_key

    @property
    def region(self):  # type: ignore[no-untyped-def]
        return self.model.engine.regions[self.region_key]

    def snapshot(self) -> dict[str, float | str]:
        region = self.region
        return {
            "region_key": self.region_key,
            "name": region.name,
            "population_m": region.population_m,
            "economy": region.economy,
            "climate": region.climate,
            "stability": region.stability,
            "border_openness": region.border_openness,
            "youth_ratio": region.youth_ratio,
            "gini": region.gini,
            "incoming": region.incoming,
            "outgoing": region.outgoing,
        }


class DiseaseSpreadMesaModel(Model):
    """Mesa model facade around the existing deterministic simulation engine."""

    def __init__(self, use_real_data: bool = True, disease: str = "covid19") -> None:
        super().__init__()
        self.engine = SimulationEngine(use_real_data=use_real_data, disease=disease)
        self.running = True
        self.region_agents = {
            key: RegionAgent(self, key) for key in self.engine.regions
        }
        self.datacollector = DataCollector(
            model_reporters={
                "simulation_day": lambda m: m.engine.simulation_day,
                "world_population_m": lambda m: round(
                    sum(region.population_m for region in m.engine.regions.values()), 2
                ),
                "flow_volume_m": lambda m: round(m.engine._tick_flow_volume, 2),  # noqa: SLF001
                "active_events": lambda m: len(m.engine.active_events),
            },
            agent_reporters={
                "population_m": lambda agent: round(agent.region.population_m, 2),
                "economy": lambda agent: round(agent.region.economy, 4),
                "climate": lambda agent: round(agent.region.climate, 4),
                "stability": lambda agent: round(agent.region.stability, 4),
                "border_openness": lambda agent: round(agent.region.border_openness, 4),
                "youth_ratio": lambda agent: round(agent.region.youth_ratio, 4),
                "gini": lambda agent: round(agent.region.gini, 4),
            },
        )
        self.datacollector.collect(self)

    def advance(self, dt: float, speed_multiplier: float) -> None:
        previous_day = self.engine.simulation_day
        self.engine.advance(dt, speed_multiplier)
        if self.engine.simulation_day != previous_day:
            self.datacollector.collect(self)

    def step(self) -> None:
        self.step_once()

    def step_once(self) -> None:
        self.engine.step_once()
        self.datacollector.collect(self)

    def load_scenario(self, path: Path) -> str:
        name = self.engine.load_scenario(path)
        self.region_agents = {
            key: RegionAgent(self, key) for key in self.engine.regions
        }
        self.datacollector.collect(self)
        return name

    def trigger_event(self, region_key: str, event_key: str) -> None:
        self.engine.trigger_event(region_key, event_key)

    def run_headless(self, steps: int) -> list[dict[str, Any]]:
        """Run a batch of simulation ticks and return per-step model metrics."""
        rows: list[dict[str, Any]] = []
        for _ in range(steps):
            self.step_once()
            regions = list(self.engine.regions.values())
            inf = sum(r.infectious_m for r in regions)
            num = sum(r.r0 * (r.susceptible_m / r.population_m) * r.infectious_m
                      for r in regions if r.population_m > 0)
            rows.append({
                "simulation_day": self.engine.simulation_day,
                "world_population_m": round(sum(r.population_m for r in regions), 2),
                "flow_volume_m": round(self.engine._tick_flow_volume, 2),  # noqa: SLF001
                "active_events": len(self.engine.active_events),
                "susceptible_m": round(sum(r.susceptible_m for r in regions), 2),
                "exposed_m": round(sum(r.exposed_m for r in regions), 3),
                "infectious_m": round(inf, 3),
                "recovered_m": round(sum(r.recovered_m for r in regions), 2),
                "vaccinated_m": round(sum(r.vaccinated_m for r in regions), 2),
                "r_eff": round(num / inf, 3) if inf > 0 else 0.0,
            })
        return rows
