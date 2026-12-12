"""Disease spread simulation engine — pure logic, no UI dependencies."""

from __future__ import annotations

import json
import math
import random
from dataclasses import fields
from pathlib import Path
from typing import TypeAlias

from simulation.config import DAYS_PER_TICK, TICK_INTERVAL, TICK_SCALE
from simulation.diseases import DEFAULT_DISEASE, DiseaseProfile, get_disease
from simulation.events import EVENT_BY_KEY, EVENT_TYPES, ActiveEvent
from simulation.history import HistoryTracker
from simulation.models import InfectionFlow, Region
from simulation.treaties import treaty_bonus

_REGION_FIELDS = {f.name for f in fields(Region)}
_DATA_PATH = Path(__file__).parent / "data" / "regions.json"
_CALIBRATED_PATH = Path(__file__).parent / "data" / "regions_calibrated.json"
_SCENARIOS_DIR = Path(__file__).parent / "data" / "scenarios"
_TRAVEL_RATES_PATH = Path(__file__).parent / "data" / "travel_rates.json"


def _load_travel_rates() -> dict[str, dict[str, float]]:
    if not _TRAVEL_RATES_PATH.exists():
        return {}
    with _TRAVEL_RATES_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def _rk4_seir_day(
    S: float, E: float, I: float, R: float,
    beta: float, sigma: float, gamma: float, N: float,
) -> tuple[float, float, float, float]:
    """One day of RK4-integrated SEIR. Returns updated (S, E, I, R)."""
    def f(s: float, e: float, i: float) -> tuple[float, float, float, float]:
        lam = beta * i / N if N > 0 else 0.0
        return -lam * s, lam * s - sigma * e, sigma * e - gamma * i, gamma * i

    k1 = f(S, E, I)
    k2 = f(S + 0.5 * k1[0], E + 0.5 * k1[1], I + 0.5 * k1[2])
    k3 = f(S + 0.5 * k2[0], E + 0.5 * k2[1], I + 0.5 * k2[2])
    k4 = f(S + k3[0], E + k3[1], I + k3[2])
    return (
        max(0.0, S + (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0]) / 6),
        max(0.0, E + (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1]) / 6),
        max(0.0, I + (k1[2] + 2 * k2[2] + 2 * k3[2] + k4[2]) / 6),
        max(0.0, R + (k1[3] + 2 * k2[3] + 2 * k3[3] + k4[3]) / 6),
    )

DotPoint: TypeAlias = tuple[float, float, str]
DotCache: TypeAlias = dict[str, list[DotPoint]]


class SimulationEngine:
    """Owns all mutable simulation state and advances it each frame."""

    def __init__(self, use_real_data: bool = True, disease: str = DEFAULT_DISEASE) -> None:
        data_path = (
            _CALIBRATED_PATH
            if use_real_data and _CALIBRATED_PATH.exists()
            else _DATA_PATH
        )
        self.regions: dict[str, Region] = _load_regions(data_path)
        self._data_path = data_path
        self._disease_key: str = disease
        self._disease: DiseaseProfile = get_disease(disease)
        self._travel_rates: dict[str, dict[str, float]] = _load_travel_rates()
        self.flows: list[InfectionFlow] = []
        self.dot_cache: DotCache = {}
        self.active_events: list[ActiveEvent] = []
        self.transmission_network: dict[tuple[str, str], float] = {}
        self.history = HistoryTracker()
        self.simulation_day: int = 0
        self._tick_seconds: float = 0.0
        self._last_tick: float = 0.0
        self._tick_count: int = 0      # for climate-change cadence
        self._tick_flow_volume: float = 0.0  # total migrants moved this tick
        # region_key → sim-day until which that region is immune to pandemic
        self._pandemic_immune: dict[str, int] = {}
        self._behaviour_response: bool = True   # spontaneous distancing on/off
        self._apply_disease_params()
        self._initialize_seir()
        self._rebuild_dot_cache()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def advance(self, dt: float, speed_multiplier: float) -> None:
        """Move the simulation forward by *dt* real-time seconds."""
        scaled = dt * speed_multiplier
        self._tick_seconds += scaled

        for flow in list(self.flows):
            flow.age += scaled
            if flow.progress >= 1.0:
                self.flows.remove(flow)

        if self._tick_seconds - self._last_tick >= TICK_INTERVAL:
            self._last_tick = self._tick_seconds
            self.simulation_day += DAYS_PER_TICK
            self._simulate_step()

    def step_once(self) -> None:
        """Force exactly one simulation tick (used when paused)."""
        self.simulation_day += DAYS_PER_TICK
        self._simulate_step()

    def load_scenario(self, path: Path) -> str:
        """Reset to baseline and apply scenario parameter overrides.
        Returns the scenario display name."""
        self.regions = _load_regions(self._data_path)
        self.flows = []
        self.active_events = []
        self.transmission_network = {}
        self.history = HistoryTracker()
        self.simulation_day = 0
        self._tick_seconds = 0.0
        self._last_tick = 0.0
        self._tick_count = 0
        self._tick_flow_volume = 0.0
        self._pandemic_immune = {}

        with path.open(encoding="utf-8") as fh:
            scenario = json.load(fh)

        # A scenario may select a disease profile (e.g. a more infectious variant).
        disease_key = scenario.get("disease")
        if disease_key:
            try:
                self.set_disease(disease_key)
            except KeyError:
                pass

        # Write baseline epidemiological params from the disease profile FIRST,
        # so the region_overrides below can override r0 / incubation / infectious.
        self._apply_disease_params()

        # Scenario-level epidemiological knobs (vaccine rollout timing & efficacy).
        if "vaccine_available_day" in scenario:
            self._vaccine_available_day = float(scenario["vaccine_available_day"])
        if "vaccine_efficacy" in scenario:
            self._vaccine_efficacy = float(scenario["vaccine_efficacy"])
        self._behaviour_response = bool(scenario.get("behaviour_response", True))

        for rk, overrides in scenario.get("region_overrides", {}).items():
            if rk in self.regions:
                region = self.regions[rk]
                for field_name, val in overrides.items():
                    if hasattr(region, field_name):
                        setattr(region, field_name, val)

        # Reset compartments AFTER overrides so susceptible_m matches any
        # population_m override (epidemiological params set above are preserved).
        self._initialize_seir()

        # Reproducible seeding: a scenario can declare the outbreak(s) it begins
        # with, so headless experiments are deterministic and comparable.
        for seed_event in scenario.get("seed_events", []):
            rk = seed_event.get("region")
            ek = seed_event.get("event")
            if ek and rk in self.regions:
                self.trigger_event(rk, ek)

        self._rebuild_dot_cache()
        return scenario.get("name", path.stem)

    def trigger_event(self, region_key: str, event_key: str) -> None:
        """Manually start (or restart) an event in the given region.

        Conflicting events (as declared in EventType.conflicts) are automatically
        removed so contradictory states cannot coexist.
        """
        et = next((e for e in EVENT_TYPES if e.key == event_key), None)
        if et is None:
            return
        # Remove the same event type AND any events that conflict with it
        blocked = et.conflicts | {event_key}
        self.active_events = [
            ev for ev in self.active_events
            if not (ev.region_key == region_key and ev.event_type.key in blocked)
        ]
        duration = random.randint(et.min_days, et.max_days)
        self.active_events.append(ActiveEvent(
            event_type=et,
            region_key=region_key,
            start_day=self.simulation_day,
            end_day=self.simulation_day + duration,
        ))

    @property
    def disease_key(self) -> str:
        return self._disease_key

    @property
    def disease(self) -> DiseaseProfile:
        return self._disease

    def set_disease(self, key: str) -> None:
        """Switch the active disease profile and re-seed SEIR parameters."""
        self._disease_key = key
        self._disease = get_disease(key)
        self._apply_disease_params()

    @staticmethod
    def scenarios() -> list[tuple[str, Path]]:
        """Return list of (display_name, path) for all available scenarios."""
        result = []
        for p in sorted(_SCENARIOS_DIR.glob("*.json")):
            try:
                with p.open(encoding="utf-8") as fh:
                    data = json.load(fh)
                result.append((data.get("name", p.stem), p))
            except Exception:  # noqa: BLE001
                result.append((p.stem, p))
        return result

    # ------------------------------------------------------------------
    # Effective parameters (base region values + active event deltas)
    # ------------------------------------------------------------------

    def _effective_params(self, region_key: str) -> tuple[float, float, float]:
        region = self.regions[region_key]
        e, c, s = region.economy, region.climate, region.stability
        for ev in self.active_events:
            if ev.region_key == region_key:
                e += ev.event_type.economy_delta
                c += ev.event_type.climate_delta
                s += ev.event_type.stability_delta
        return max(0.05, min(1.0, e)), max(0.05, min(1.0, c)), max(0.05, min(1.0, s))

    def _effective_attractiveness(self, region_key: str) -> float:
        e, c, s = self._effective_params(region_key)
        return e * 0.45 + c * 0.20 + s * 0.35

    # ------------------------------------------------------------------
    # Transmission network bonus
    # ------------------------------------------------------------------

    def _transmission_network_bonus(self, src_key: str, tgt_key: str) -> float:
        """Small infectivity bonus for an established transmission corridor."""
        cumulative = self.transmission_network.get((src_key, tgt_key), 0.0)
        return min(0.06, math.log1p(cumulative * 0.02) * 0.015)

    # ------------------------------------------------------------------
    # Transmission type classification
    # ------------------------------------------------------------------

    def _transmission_type(self, src_key: str) -> str:
        eff_e, _, eff_s = self._effective_params(src_key)
        event_keys = {
            ev.event_type.key for ev in self.active_events
            if ev.region_key == src_key
        }
        forced_outbreak = {"war", "revolution", "genocide"}
        if event_keys & forced_outbreak or eff_s < 0.30:
            return "forced"
        if "dictatorship" in event_keys and eff_s < 0.40:
            return "forced"
        if eff_e > 0.72:
            return "contact"
        return "airborne"

    # ------------------------------------------------------------------
    # Event lifecycle
    # ------------------------------------------------------------------

    def _expire_events(self) -> None:
        expiring = [ev for ev in self.active_events if ev.end_day <= self.simulation_day]
        for ev in expiring:
            if ev.event_type.key == "pandemic":
                immune_duration = random.randint(900, 1800)
                self._pandemic_immune[ev.region_key] = self.simulation_day + immune_duration
                region = self.regions.get(ev.region_key)
                if region:
                    region.r0 = 2.5   # reset to endemic baseline
        self.active_events = [
            ev for ev in self.active_events
            if ev.end_day > self.simulation_day
        ]

    # ------------------------------------------------------------------
    # Conditional probability chains
    # ------------------------------------------------------------------

    def _conditional_probability(
        self,
        region_key: str,
        et_key: str,
        active_keys: set[str],
    ) -> float:
        """Return effective per-tick probability for *et_key* in *region_key*.

        The base probability from EVENT_TYPES is amplified by:
          • co-active events (cascade chains)
          • region state (climate, gini, youth_ratio, overpopulation)
        This produces emergent chains like drought → famine → epidemic.
        """
        et = EVENT_BY_KEY.get(et_key)
        if et is None or et.probability == 0.0:
            return 0.0
        region = self.regions[region_key]
        p = et.probability

        # ── Drought ─────────────────────────────────────────────────────
        if et_key == "drought":
            if region.climate < 0.45:
                p += (0.45 - region.climate) * 0.030   # drier climate → more drought
            if "overpopulation" in active_keys:
                p += 0.005   # pressure on water/land

        # ── Famine ──────────────────────────────────────────────────────
        elif et_key == "famine":
            if "drought" in active_keys:
                p += 0.040   # drought is the leading cause of famine
            if "overpopulation" in active_keys:
                p += 0.022   # too many mouths
            if "disaster" in active_keys:
                p += 0.015   # destroyed crops / infrastructure
            if region.climate < 0.35:
                p += 0.018   # extreme climate = crop failure baseline
            if region.economy < 0.40:
                p += 0.010   # poor countries can't buffer shortfalls

        # ── Epidemic ────────────────────────────────────────────────────
        elif et_key == "epidemic":
            if "war" in active_keys:
                p += 0.028   # historically wars kill more via disease than battle
            if "famine" in active_keys:
                p += 0.022   # malnutrition → immune collapse
            if "drought" in active_keys:
                p += 0.010   # contaminated water sources
            if "disaster" in active_keys:
                p += 0.008   # destroyed sanitation
            if region.climate < 0.40:
                p += 0.005   # hot/wet climate breeds pathogens

        # ── Revolution ──────────────────────────────────────────────────
        elif et_key == "revolution":
            if "crisis" in active_keys:
                p += 0.016   # economic hardship → unrest
            if "famine" in active_keys:
                p += 0.022   # starvation is the classic spark
            if "epidemic" in active_keys:
                p += 0.008   # disease → resentment toward government
            if "overpopulation" in active_keys:
                p += 0.007   # resource competition
            # Inequality amplifier — high gini means the poor have nothing to lose
            if region.gini > 0.40:
                p += (region.gini - 0.40) * 0.060
            # Fragile states tip over more easily
            if region.stability < 0.40:
                p *= 2.0

        # ── Crisis ──────────────────────────────────────────────────────
        elif et_key == "crisis":
            if "war" in active_keys:
                p += 0.014   # war destroys productive capacity
            if "revolution" in active_keys:
                p += 0.012   # instability scares investment
            if "demographic_crisis" in active_keys:
                p += 0.009   # shrinking workforce
            if "famine" in active_keys:
                p += 0.008   # destroyed agriculture
            if region.youth_ratio < 0.28:
                p += (0.28 - region.youth_ratio) * 0.04   # aging workforce drag

        # ── Disaster ────────────────────────────────────────────────────
        elif et_key == "disaster":
            if region.climate < 0.40:
                p += (0.40 - region.climate) * 0.030   # degraded climate = more extremes
            if "drought" in active_keys:
                p += 0.006   # droughts precede wildfires, dust storms

        # ── War ─────────────────────────────────────────────────────────
        elif et_key == "war":
            if "revolution" in active_keys:
                p += 0.004   # internal conflict can escalate
            if region.stability < 0.35:
                p += (0.35 - region.stability) * 0.015

        # ── Populism ────────────────────────────────────────────────────
        elif et_key == "populism":
            inflow_ratio = (region.incoming / region.population_m
                            if region.population_m > 0 else 0.0)
            if inflow_ratio > 0.03:
                p += (inflow_ratio - 0.03) * 1.20   # rapid influx triggers backlash
            if region.stability < 0.55:
                p += (0.55 - region.stability) * 0.025
            if "crisis" in active_keys:
                p += 0.012   # economic pain + immigration = populist surge
            if "epidemic" in active_keys:
                p += 0.008   # fear of disease from migrants

        # ── Boom ────────────────────────────────────────────────────────
        elif et_key == "boom":
            if "stabilization" in active_keys:
                p += 0.005   # political stability attracts investment
            if region.youth_ratio > 0.45:
                p += (region.youth_ratio - 0.45) * 0.012  # young workforce = growth

        # ── Stabilization ───────────────────────────────────────────────
        elif et_key == "stabilization":
            if "boom" in active_keys:
                p += 0.006   # prosperity buys peace
            # Peaceful regions stabilise faster
            if region.stability > 0.65:
                p += (region.stability - 0.65) * 0.012

        # ── Pandemic ────────────────────────────────────────────────────
        elif et_key == "pandemic":
            # Immune regions cannot be re-infected
            if self.simulation_day <= self._pandemic_immune.get(region_key, 0):
                return 0.0
            for nbr_key in region.neighbors:
                for ev in self.active_events:
                    if ev.event_type.key == "pandemic" and ev.region_key == nbr_key:
                        age_ticks = (self.simulation_day - ev.start_day) / DAYS_PER_TICK
                        p += 0.20 * (0.5 ** (age_ticks / 8.0))
                        break
            if "epidemic" in active_keys:
                p += 0.018
            if region.economy < 0.50:
                p += (0.50 - region.economy) * 0.018
            if region.carrying_capacity_m > 0:
                density = region.population_m / region.carrying_capacity_m
                if density > 0.80:
                    p += (density - 0.80) * 0.025

        # ── Flood ───────────────────────────────────────────────────────
        elif et_key == "flood":
            if "disaster" in active_keys:
                p += 0.030   # extreme weather → flooding
            if region.climate < 0.50:
                p += (0.50 - region.climate) * 0.020   # degraded environment = more floods
            if abs(region.lat) < 30:
                p += 0.004   # tropical regions flood more

        # ── Wildfire ────────────────────────────────────────────────────
        elif et_key == "wildfire":
            if "drought" in active_keys:
                p += 0.050   # dry conditions are the main driver
            if "disaster" in active_keys:
                p += 0.020
            if region.climate < 0.45:
                p += (0.45 - region.climate) * 0.030

        # ── Earthquake ──────────────────────────────────────────────────
        elif et_key == "earthquake":
            pass   # purely geological, no chain bonuses

        # ── Volcanic ────────────────────────────────────────────────────
        elif et_key == "volcanic":
            pass   # geological

        # ── Dictatorship ────────────────────────────────────────────────
        elif et_key == "dictatorship":
            if "revolution" in active_keys:
                p += 0.025   # power vacuums invite strongmen
            if "war" in active_keys:
                p += 0.012   # wartime leaders consolidate power
            if region.stability < 0.35:
                p += (0.35 - region.stability) * 0.040

        # ── Genocide ────────────────────────────────────────────────────
        elif et_key == "genocide":
            if "war" in active_keys:
                p += 0.020
            if "dictatorship" in active_keys:
                p += 0.025   # authoritarian regimes enable mass violence
            if region.stability < 0.25:
                p += (0.25 - region.stability) * 0.060

        # ── Cyberattack ─────────────────────────────────────────────────
        elif et_key == "cyberattack":
            # Richer, more digital regions are more exposed
            if region.economy > 0.70:
                p += (region.economy - 0.70) * 0.015
            # Spreads through shared infrastructure / supply chain
            for nbr_key in region.neighbors:
                if any(ev.event_type.key == "cyberattack" and ev.region_key == nbr_key
                       for ev in self.active_events):
                    p += 0.06
                    break

        # ── Hyperinflation ──────────────────────────────────────────────
        elif et_key == "hyperinflation":
            if "war" in active_keys:
                p += 0.020   # war printing money
            if "crisis" in active_keys:
                p += 0.015
                if region.economy < 0.40:
                    p += (0.40 - region.economy) * 0.040   # fragile economies tip over
            if "financial_crash" in active_keys:
                p += 0.025

        # ── Financial crash ─────────────────────────────────────────────
        elif et_key == "financial_crash":
            if "crisis" in active_keys:
                p += 0.015
            if "war" in active_keys:
                p += 0.008
            # Contagion from any neighbour with a crash
            for nbr_key in region.neighbors:
                if any(ev.event_type.key == "financial_crash" and ev.region_key == nbr_key
                       for ev in self.active_events):
                    p += 0.080
                    break

        # ── Environmental sterilization ─────────────────────────────────
        elif et_key == "env_sterilization":
            if "volcanic" in active_keys:
                p += 0.015   # radioactive ash, lava fields
            if "disaster" in active_keys:
                p += 0.012
            if "drought" in active_keys:
                p += 0.008
            if region.climate < 0.30:
                p += (0.30 - region.climate) * 0.030   # already-degraded environment

        return min(0.35, p)   # hard cap: never >35% per tick

    # ------------------------------------------------------------------
    # Event spawning
    # ------------------------------------------------------------------

    def _check_new_events(self) -> None:
        for region_key in self.regions:
            region = self.regions[region_key]
            here = [ev for ev in self.active_events if ev.region_key == region_key]
            active_keys = {ev.event_type.key for ev in here}

            # --- Hard condition triggers (bypass the 2-event cap) ---
            if (region.carrying_capacity_m > 0
                    and region.population_m / region.carrying_capacity_m > 1.35
                    and "overpopulation" not in active_keys):
                self._auto_trigger(region_key, "overpopulation")
                active_keys.add("overpopulation")

            if region.youth_ratio < 0.23 and "demographic_crisis" not in active_keys:
                self._auto_trigger(region_key, "demographic_crisis")
                active_keys.add("demographic_crisis")

            # Pandemic spreads regardless of the 2-event cap, but only if the
            # region is not currently immune (no recent recovery).
            immune_until = self._pandemic_immune.get(region_key, 0)
            if "pandemic" not in active_keys and self.simulation_day > immune_until:
                for ev in self.active_events:
                    if ev.event_type.key != "pandemic":
                        continue
                    if ev.region_key not in region.neighbors:
                        continue
                    age_days = self.simulation_day - ev.start_day
                    # 20% per 15-day baseline at start, halving every ~120 days;
                    # * TICK_SCALE keeps the calendar spread rate tick-length independent
                    spread_p = 0.20 * (0.5 ** (age_days / 120.0)) * TICK_SCALE
                    if random.random() < spread_p:
                        self._auto_trigger(region_key, "pandemic")
                        active_keys.add("pandemic")
                    break

            # --- Random / conditional events (max 2 per region) ---
            if len(here) >= 2:
                continue

            blocked_keys: set[str] = set()
            for ev in here:
                blocked_keys |= ev.event_type.conflicts

            for et in EVENT_TYPES:
                if et.probability == 0.0:
                    continue
                if et.key in active_keys or et.key in blocked_keys:
                    continue
                prob = self._conditional_probability(region_key, et.key, active_keys)
                if random.random() < prob * TICK_SCALE:
                    duration = random.randint(et.min_days, et.max_days)
                    self.active_events.append(ActiveEvent(
                        event_type=et,
                        region_key=region_key,
                        start_day=self.simulation_day,
                        end_day=self.simulation_day + duration,
                    ))
                    break

    def _auto_trigger(self, region_key: str, event_key: str) -> None:
        """Spawn a condition-driven event (bypasses random roll)."""
        et = EVENT_BY_KEY.get(event_key)
        if et is None:
            return
        duration = random.randint(et.min_days, et.max_days)
        self.active_events.append(ActiveEvent(
            event_type=et,
            region_key=region_key,
            start_day=self.simulation_day,
            end_day=self.simulation_day + duration,
        ))

    # ------------------------------------------------------------------
    # Core simulation step
    # ------------------------------------------------------------------

    def _simulate_step(self) -> None:
        self._expire_events()
        self._check_new_events()

        for region in self.regions.values():
            region.incoming = 0.0
            region.outgoing = 0.0
            region.remittances_boost = 0.0

        planned: list[tuple[str, str, float]] = []

        for src_key, source in self.regions.items():
            src_attr = self._effective_attractiveness(src_key)
            eff_e, _c, eff_s = self._effective_params(src_key)

            # Candidate destinations: only neighbours that are more attractive
            better: list[tuple[str, float]] = []
            for nbr_key in source.neighbors:
                tgt_attr = (
                    self._effective_attractiveness(nbr_key)
                    + self._transmission_network_bonus(src_key, nbr_key)
                )
                if tgt_attr > src_attr + 0.02:
                    better.append((nbr_key, tgt_attr))

            if not better:
                continue

            # Active events in this region
            src_event_keys = {
                ev.event_type.key for ev in self.active_events
                if ev.region_key == src_key
            }

            # Emigration pressure — amplified by youth and poor conditions
            pressure = max(
                0.0,
                (1.15 - eff_s) * 0.7 + (0.95 - eff_e) * 0.45,
            )
            pressure *= 0.5 + source.youth_ratio * 1.0  # young populations move more

            # Inequality amplifier: even moderate economies push out lower classes
            pressure *= 1.0 + source.gini * 1.6

            # Youth bulge in a poor region = extreme emigration pressure
            if source.youth_ratio > 0.55 and eff_e < 0.55:
                pressure *= 1.0 + (source.youth_ratio - 0.55) * 3.5

            # Overpopulation multiplier
            if source.carrying_capacity_m > 0:
                overp = source.population_m / source.carrying_capacity_m
                if overp > 1.0:
                    pressure *= 1.0 + (overp - 1.0) * 2.8

            # Famine: desperate mass exodus (people flee starvation)
            if "famine" in src_event_keys:
                pressure *= 4.0

            # Epidemic: moderate push (quarantines partly offset flight)
            if "epidemic" in src_event_keys:
                pressure *= 1.5

            # Genocide: maximum flight — people flee for their lives
            if "genocide" in src_event_keys:
                pressure *= 6.0

            # Dictatorship: sustained push — no future under authoritarian rule
            if "dictatorship" in src_event_keys:
                pressure *= 1.8

            # Populism in *destination* regions reduces their effective openness
            # (handled at the openness calculation below via active_event_keys lookup)

            capacity = max(2.0, source.population_m * 0.0045)
            potential = min(source.population_m * 0.015, capacity * pressure)
            if potential <= 0.35:
                continue

            total_pull = sum(ta - src_attr for _, ta in better)
            for tgt_key, tgt_attr in better:
                share = (tgt_attr - src_attr) / total_pull
                # Border openness + treaty bonus for this corridor
                tgt_region = self.regions[tgt_key]
                tgt_event_keys = {
                    ev.event_type.key for ev in self.active_events
                    if ev.region_key == tgt_key
                }
                # Populism in destination: effective openness halved
                tgt_openness = tgt_region.border_openness
                if "populism" in tgt_event_keys:
                    tgt_openness *= 0.5
                base_openness = (source.border_openness + tgt_openness) / 2
                openness = min(1.0, base_openness + treaty_bonus(src_key, tgt_key))
                move_m = round(potential * share * openness, 2)
                if move_m >= 0.18:
                    planned.append((src_key, tgt_key, move_m))

        # Accumulators for secondary effects resolved after all flows are placed
        contact_outflows:  dict[str, float] = {}
        airborne_outflows: dict[str, float] = {}

        for src_key, tgt_key, move_m in planned:
            source = self.regions[src_key]
            target = self.regions[tgt_key]
            actual = min(move_m, max(0.0, source.population_m - 15)) * TICK_SCALE
            if actual <= 0:
                continue

            # SEIR proportional transfer: migrants carry their disease state
            n_src = source.population_m
            if n_src > 0:
                s_f = source.susceptible_m / n_src
                e_f = source.exposed_m / n_src
                i_f = source.infectious_m / n_src
                r_f = source.recovered_m / n_src
                v_f = source.vaccinated_m / n_src
                source.susceptible_m  = max(0.0, source.susceptible_m  - actual * s_f)
                source.exposed_m      = max(0.0, source.exposed_m      - actual * e_f)
                source.infectious_m   = max(0.0, source.infectious_m   - actual * i_f)
                source.recovered_m    = max(0.0, source.recovered_m    - actual * r_f)
                source.vaccinated_m   = max(0.0, source.vaccinated_m   - actual * v_f)
                target.susceptible_m += actual * s_f
                target.exposed_m     += actual * e_f
                target.infectious_m  += actual * i_f
                target.recovered_m   += actual * r_f
                target.vaccinated_m  += actual * v_f

            source.population_m -= actual
            target.population_m += actual
            source.outgoing += actual
            target.incoming += actual

            # Track cumulative corridor flow (transmission network)
            pair = (src_key, tgt_key)
            self.transmission_network[pair] = self.transmission_network.get(pair, 0.0) + actual

            # Demographics: youth spread more → ages source, rejuvenates target
            age_shift = actual * 0.002 / max(1.0, source.population_m)
            source.youth_ratio = max(0.20, source.youth_ratio - age_shift)
            target.youth_ratio = min(0.75, target.youth_ratio + age_shift * 0.6)

            ttype = self._transmission_type(src_key)
            if ttype == "contact":
                contact_outflows[src_key] = contact_outflows.get(src_key, 0.0) + actual
            elif ttype == "airborne":
                airborne_outflows[src_key] = airborne_outflows.get(src_key, 0.0) + actual

            self.flows.append(InfectionFlow(
                source=src_key,
                target=tgt_key,
                people_m=actual,
                duration=max(0.8, _distance(source, target) / 340),
                transmission_type=ttype,
            ))

        self._tick_flow_volume = sum(m for _, _, m in planned) * TICK_SCALE

        self._apply_brain_drain(contact_outflows)
        self._apply_remittances(airborne_outflows)
        self._apply_overpopulation_pressure()
        self._apply_immigration_saturation()
        self._apply_aging_economy()
        self._apply_populism()
        self._apply_dictatorship()
        self._apply_return_migration()
        self._apply_contagion()
        self._apply_earthquake_shock()
        self._apply_volcanic_climate()
        self._apply_genocide()
        self._apply_hyperinflation()
        self._apply_env_sterilization()
        self._apply_pandemic_mortality()
        self._apply_natural_change()
        self._apply_aging()

        # SEIR: airline travel seeding → intra-region dynamics → ABM policy
        self._seir_baseline_travel()
        self._seed_seir_from_events()
        self._seir_vaccination()
        self._seir_waning()
        self._seir_intra_step()
        self._seir_agent_policy()

        # Climate change: slow permanent degradation every 50 ticks (~750 sim-days)
        self._tick_count += 1
        if self._tick_count % max(1, round(750 / DAYS_PER_TICK)) == 0:
            self._apply_climate_change()

        self.history.record(
            self.simulation_day, self.regions, self.active_events,
            flow_volume=self._tick_flow_volume,
        )
        self._rebuild_dot_cache()

    # ------------------------------------------------------------------
    # Secondary effect mechanics
    # ------------------------------------------------------------------

    def _apply_brain_drain(self, contact_outflows: dict[str, float]) -> None:
        """Losing medical specialists erodes the source region's healthcare capacity."""
        for region_key, outflow in contact_outflows.items():
            region = self.regions[region_key]
            drain = min(0.005, outflow * 0.001 / max(1.0, region.population_m))
            region.economy = max(0.05, round(region.economy - drain, 4))

    def _apply_remittances(self, airborne_outflows: dict[str, float]) -> None:
        """Airborne spread carries medical aid/supplies back to source region."""
        for region_key, outflow in airborne_outflows.items():
            region = self.regions[region_key]
            boost = min(0.003, outflow * 0.0006 / max(1.0, region.population_m))
            region.remittances_boost = round(boost, 4)
            region.economy = min(1.0, round(region.economy + boost, 4))

    def _apply_overpopulation_pressure(self) -> None:
        """Exceeding carrying capacity → resource strain → economy + stability decay."""
        for region in self.regions.values():
            cap = region.carrying_capacity_m
            if cap <= 0:
                continue
            ratio = region.population_m / cap
            if ratio > 1.0:
                excess = ratio - 1.0
                region.economy   = max(0.05, round(region.economy   - excess * 0.0005 * TICK_SCALE, 4))
                region.stability = max(0.05, round(region.stability - excess * 0.0004 * TICK_SCALE, 4))

    def _apply_immigration_saturation(self) -> None:
        """Rapid immigration → social tension → stability drop → border tightening."""
        for region in self.regions.values():
            if region.population_m <= 0:
                continue
            inflow_ratio = region.incoming / region.population_m
            if inflow_ratio > 0.035 * TICK_SCALE:
                # Social stress from fast demographic change
                stress = (inflow_ratio - 0.035 * TICK_SCALE) * 0.9
                region.stability = max(0.05, round(region.stability - stress * 0.0025, 4))
            if inflow_ratio > 0.07 * TICK_SCALE:
                # Political backlash: borders tighten (populist response)
                region.border_openness = max(0.12, round(region.border_openness - 0.006 * TICK_SCALE, 3))

    def _apply_populism(self) -> None:
        """While populism is active, border_openness erodes each tick.

        IRL: populist governments pass increasingly restrictive migration laws.
        When the event expires the border slowly recovers via natural drift.
        """
        for ev in self.active_events:
            if ev.event_type.key != "populism":
                continue
            region = self.regions.get(ev.region_key)
            if region is None:
                continue
            region.border_openness = max(0.08, round(region.border_openness - 0.004 * TICK_SCALE, 3))

    def _apply_aging_economy(self) -> None:
        """Aging populations (low youth_ratio) create labour-shortage drag on economy."""
        for region in self.regions.values():
            if region.youth_ratio < 0.27:
                deficit = 0.27 - region.youth_ratio
                region.economy = max(0.05, round(region.economy - deficit * 0.0006 * TICK_SCALE, 4))

    def _apply_return_migration(self) -> None:
        """When a source region becomes more attractive than the destination,
        part of the accumulated transmission network reverses direction.

        IRL: disease pressure eases → infected populations recover and return.
        Return flows carry contact-type transmission (lower spread risk).
        """
        for (src_key, tgt_key), cumulative in list(self.transmission_network.items()):
            if cumulative < 1.5:
                continue
            src_attr = self._effective_attractiveness(src_key)
            tgt_attr = self._effective_attractiveness(tgt_key)
            gap = src_attr - tgt_attr
            if gap < 0.07:          # source must be meaningfully better
                continue
            return_rate = min(0.12, gap * 0.25) * 0.012 * TICK_SCALE  # fraction of network per tick
            return_m = round(cumulative * return_rate, 2)
            if return_m < 0.10 * TICK_SCALE:
                continue
            src = self.regions[src_key]
            tgt = self.regions[tgt_key]
            actual = min(return_m, max(0.0, tgt.population_m - 15))
            if actual <= 0:
                continue
            tgt.population_m = round(tgt.population_m - actual, 2)
            src.population_m = round(src.population_m + actual, 2)
            self.transmission_network[(src_key, tgt_key)] = max(0.0, cumulative - actual)
            # Return flow brings healthcare resources → small economy & youth boost
            src.economy = min(1.0, round(src.economy + actual * 0.00004, 4))
            age_shift = actual * 0.001 / max(1.0, src.population_m)
            src.youth_ratio = min(0.75, src.youth_ratio + age_shift)
            self.flows.append(InfectionFlow(
                source=tgt_key,
                target=src_key,
                people_m=actual,
                duration=max(0.8, _distance(src, tgt) / 340),
                transmission_type="contact",
            ))

    def _apply_contagion(self) -> None:
        """Economic crises and wars spill over to neighbouring regions."""
        # (attribute, neighbour_strength)
        contagion_map = {
            "crisis":          ("economy",   0.09),
            "financial_crash": ("economy",   0.18),
            "hyperinflation":  ("economy",   0.10),
            "war":             ("economy",   0.07),
            "revolution":      ("economy",   0.05),
            "epidemic":        ("stability", 0.06),
            "pandemic":        ("stability", 0.04),
            "flood":           ("economy",   0.03),
            "cyberattack":     ("economy",   0.05),
        }
        for ev in self.active_events:
            mapping = contagion_map.get(ev.event_type.key)
            if mapping is None:
                continue
            attr, strength = mapping
            source_region = self.regions.get(ev.region_key)
            if source_region is None:
                continue
            for nbr_key in source_region.neighbors:
                nbr = self.regions[nbr_key]
                current = getattr(nbr, attr)
                delta = abs(getattr(ev.event_type, f"{attr}_delta")) * strength * 0.004 * TICK_SCALE
                setattr(nbr, attr, max(0.05, round(current - delta, 4)))

        # Financial crash: global contagion (2008-style) — even non-neighbours feel it
        for ev in self.active_events:
            if ev.event_type.key != "financial_crash":
                continue
            for region_key, region in self.regions.items():
                if region_key == ev.region_key:
                    continue
                region.economy = max(0.05, round(region.economy - 0.00035 * TICK_SCALE, 4))

    def _apply_earthquake_shock(self) -> None:
        """One-time population loss on the tick an earthquake starts.

        Kills 1–5 % of the population instantly (magnitude varies randomly).
        Also applies an extra economy hit on top of the event delta
        (destroyed infrastructure takes years to rebuild).
        """
        for ev in self.active_events:
            if ev.event_type.key != "earthquake":
                continue
            if ev.start_day != self.simulation_day:  # only the very first tick
                continue
            region = self.regions.get(ev.region_key)
            if region is None:
                continue
            mortality = random.uniform(0.010, 0.050)
            old_pop = region.population_m
            region.population_m = max(5.0, round(region.population_m * (1 - mortality), 2))
            region.economy = max(0.05, round(region.economy - 0.08, 4))
            if old_pop > 0:
                survival = region.population_m / old_pop
                region.susceptible_m = max(0.0, region.susceptible_m * survival)
                region.exposed_m     = max(0.0, region.exposed_m     * survival)
                region.infectious_m  = max(0.0, region.infectious_m  * survival)
                region.recovered_m   = max(0.0, region.recovered_m   * survival)
                region.vaccinated_m  = max(0.0, region.vaccinated_m  * survival)

    def _apply_volcanic_climate(self) -> None:
        """Active volcanic eruption degrades climate in neighbouring regions.

        Ash clouds and aerosols reduce sunlight globally — especially
        in adjacent regions. A major eruption can cause a "volcanic winter".
        """
        for ev in self.active_events:
            if ev.event_type.key != "volcanic":
                continue
            # One-time shock on start tick
            if ev.start_day == self.simulation_day:
                region = self.regions.get(ev.region_key)
                if region:
                    mortality = random.uniform(0.003, 0.020)
                    region.population_m = max(5.0, round(region.population_m * (1 - mortality), 2))
            source = self.regions.get(ev.region_key)
            if source is None:
                continue
            for nbr_key in source.neighbors:
                nbr = self.regions[nbr_key]
                nbr.climate = max(0.05, round(nbr.climate - 0.0006 * TICK_SCALE, 4))

    def _apply_dictatorship(self) -> None:
        """While a dictatorship is active, borders close aggressively each tick.

        Rate is twice as fast as populism — authoritarian states actively
        prevent emigration and block immigration of perceived dissidents.
        """
        for ev in self.active_events:
            if ev.event_type.key != "dictatorship":
                continue
            region = self.regions.get(ev.region_key)
            if region is None:
                continue
            region.border_openness = max(0.05, round(region.border_openness - 0.008 * TICK_SCALE, 3))

    def _apply_genocide(self) -> None:
        """Active genocide causes severe per-tick population mortality.

        ~0.8 % of population per tick regardless of economy — this is
        organised mass killing, not a disease. Over a full event duration
        (60–300 days = 4–20 ticks) a region can lose 3–15 % of its population.
        """
        for ev in self.active_events:
            if ev.event_type.key != "genocide":
                continue
            region = self.regions.get(ev.region_key)
            if region is None:
                continue
            mortality_rate = 0.008 * TICK_SCALE
            region.population_m = max(5.0, round(
                region.population_m * (1 - mortality_rate), 2
            ))
            survival = 1.0 - mortality_rate
            region.susceptible_m = max(0.0, region.susceptible_m * survival)
            region.exposed_m     = max(0.0, region.exposed_m     * survival)
            region.infectious_m  = max(0.0, region.infectious_m  * survival)
            region.recovered_m   = max(0.0, region.recovered_m   * survival)
            region.vaccinated_m  = max(0.0, region.vaccinated_m  * survival)

    def _apply_hyperinflation(self) -> None:
        """Sustained hyperinflation drives up inequality and further erodes economy.

        The poor lose savings while the rich hold hard assets — Gini rises
        every tick. The economy also continues its slow bleed on top of the
        initial event delta.
        """
        for ev in self.active_events:
            if ev.event_type.key != "hyperinflation":
                continue
            region = self.regions.get(ev.region_key)
            if region is None:
                continue
            region.gini = min(0.92, round(region.gini + 0.0025 * TICK_SCALE, 4))
            region.economy = max(0.05, round(region.economy - 0.0004 * TICK_SCALE, 4))

    def _apply_env_sterilization(self) -> None:
        """Environmental sterilization permanently degrades youth_ratio and climate.

        Toxic contamination, radiation, or persistent chemical pollution
        damages reproductive health and long-term habitability.
        Effects persist well beyond the event duration.
        """
        for ev in self.active_events:
            if ev.event_type.key != "env_sterilization":
                continue
            region = self.regions.get(ev.region_key)
            if region is None:
                continue
            region.youth_ratio = max(0.15, region.youth_ratio - 0.0004 * TICK_SCALE)
            region.climate = max(0.05, round(region.climate - 0.0008 * TICK_SCALE, 4))

    def _apply_pandemic_mortality(self) -> None:
        """Active pandemics kill directly — wealthier regions fare better (healthcare).

        Mortality rate per 15-day tick:
          • rich region (economy ~0.9): ~0.15% of population
          • poor region (economy ~0.3): ~0.45% of population
        A global pandemic peaking across all 15 regions could reduce world
        population by 5–15% over its full duration — comparable to the 1918 flu.
        """
        for ev in self.active_events:
            if ev.event_type.key != "pandemic":
                continue
            region = self.regions.get(ev.region_key)
            if region is None:
                continue
            eff_e, _, _ = self._effective_params(ev.region_key)
            base_cfr = self._disease.get("base_cfr", 0.01)
            # CFR scales with healthcare: poor regions have 3-4x higher mortality
            healthcare_factor = max(0.25, 1.5 - eff_e * 1.25)
            # CFR applies to CASES: deaths are a fraction of the people leaving the
            # infectious pool this tick, NOT of the whole population. This is what
            # makes vaccination / NPI (which cut infections) also cut deaths, and
            # brings pandemic lethality in line with the real ~CFR of the disease.
            cfr_eff = min(0.6, base_cfr * healthcare_factor)
            gamma_tick = min(1.0, DAYS_PER_TICK / max(1.0, region.infectious_days))
            loss = region.infectious_m * gamma_tick * cfr_eff
            loss = min(loss, region.infectious_m, max(0.0, region.population_m - 5.0))
            region.population_m = max(5.0, round(region.population_m - loss, 2))
            region.infectious_m = max(0.0, region.infectious_m - loss)
            region.youth_ratio = max(0.20, region.youth_ratio - 0.00005 * TICK_SCALE)

    def _apply_natural_change(self) -> None:
        for region_key, region in self.regions.items():
            eff_e, eff_c, eff_s = self._effective_params(region_key)
            base = (1.15 - eff_e) * 0.0018 + eff_c * 0.0006
            base -= max(0.0, 0.8 - eff_s) * 0.0012
            # Young population → faster natural growth
            growth = base * (0.4 + region.youth_ratio * 1.2)

            # Direct mortality from catastrophic events (subtracts from natural growth)
            event_keys = {
                ev.event_type.key for ev in self.active_events
                if ev.region_key == region_key
            }
            if "war" in event_keys:
                growth -= 0.0018   # combat + destruction kills ~0.18% per tick
            if "famine" in event_keys:
                growth -= 0.0014   # starvation kills ~0.14% per tick
            # pandemic handled separately in _apply_pandemic_mortality (runs before this)
            growth *= TICK_SCALE   # per-tick growth/mortality scaled to tick length

            old_pop = region.population_m
            region.population_m = max(5.0, round(region.population_m * (1 + growth), 2))
            delta = region.population_m - old_pop
            # Sync SEIR: births go to susceptible; deaths reduce all compartments
            if delta > 0:
                region.susceptible_m += delta
            elif delta < 0 and old_pop > 0:
                survival = region.population_m / old_pop
                region.susceptible_m = max(0.0, region.susceptible_m * survival)
                region.exposed_m     = max(0.0, region.exposed_m     * survival)
                region.infectious_m  = max(0.0, region.infectious_m  * survival)
                region.recovered_m   = max(0.0, region.recovered_m   * survival)
                region.vaccinated_m  = max(0.0, region.vaccinated_m  * survival)

    def _apply_aging(self) -> None:
        for region in self.regions.values():
            # Natural demographic aging
            region.youth_ratio = max(0.20, region.youth_ratio - 0.00004 * TICK_SCALE)

    def _apply_climate_change(self) -> None:
        """Permanent climate degradation for tropical regions (|lat| < 30°)."""
        for region in self.regions.values():
            if abs(region.lat) < 30 and region.climate > 0.15:
                region.climate = max(0.15, round(region.climate - 0.002, 4))

    # ------------------------------------------------------------------
    # SEIR mechanics
    # ------------------------------------------------------------------

    def _apply_disease_params(self) -> None:
        """Write the active disease profile's epidemiological parameters onto every
        region. Kept separate from compartment init so scenario overrides of r0 /
        incubation_days / infectious_days are not clobbered."""
        d = self._disease
        for region in self.regions.values():
            region.r0              = d["r0"]
            region.incubation_days = d["incubation_days"]
            region.infectious_days = d["infectious_days"]
        self._vaccine_available_day = float(d.get("vaccine_available_day", 99999))
        self._vaccine_efficacy = float(d.get("vaccine_efficacy", 0.0))
        # Waning immunity & seasonality (0 = disabled → permanent immunity / no forcing)
        self._immunity_days = float(d.get("immunity_days", 0.0))
        self._vaccine_immunity_days = float(d.get("vaccine_immunity_days", 0.0))
        self._seasonality = float(d.get("seasonality", 0.0))

    def _initialize_seir(self) -> None:
        """Reset SEIR compartments to a fully-susceptible population.
        Disease parameters are set separately by _apply_disease_params()."""
        for region in self.regions.values():
            region.susceptible_m   = region.population_m
            region.exposed_m       = 0.0
            region.infectious_m    = 0.0
            region.recovered_m     = 0.0
            region.vaccinated_m    = 0.0

    def _seed_seir_from_events(self) -> None:
        """Ensure active epidemic/pandemic events have a non-zero infectious seed.

        Called each tick so newly-triggered events immediately inject a seed
        and keep it alive even if SEIR dynamics would drain it to zero.
        """
        for ev in self.active_events:
            r = self.regions.get(ev.region_key)
            if r is None or r.population_m <= 0:
                continue
            N = r.population_m
            base_r0 = self._disease["r0"]
            if ev.event_type.key == "pandemic":
                # Small realistic introduction (~tens of thousands of cases),
                # NOT 0.1% of the population. A large seed starts the epidemic
                # already on the elbow of the curve and makes the peak too early.
                if r.infectious_m < 0.001:
                    seed = min(r.susceptible_m, 0.02)
                    r.infectious_m  += seed
                    r.susceptible_m  = max(0.0, r.susceptible_m - seed)
                # Use the disease's literature R0 directly (no artificial inflation).
                r.r0 = max(r.r0, base_r0)
            elif ev.event_type.key == "epidemic":
                if r.infectious_m < 0.0005:
                    seed = min(r.susceptible_m, 0.005)
                    r.infectious_m  += seed
                    r.susceptible_m  = max(0.0, r.susceptible_m - seed)
                r.r0 = max(r.r0, base_r0 * 0.75)

    def _seir_vaccination(self) -> None:
        """Move susceptibles into the vaccinated (immune) compartment.

        Vaccination starts only once the disease's vaccine becomes available
        (``self._vaccine_available_day``) and proceeds at each region's
        ``vaccination_rate`` (daily fraction of S offered a dose), scaled by
        healthcare logistics. An active anti-vax movement (event key
        ``"populism"``) cuts uptake to 30%. All-or-nothing efficacy: only the
        effectively-immunised fraction (rate x efficacy) leaves the S pool.
        """
        if self.simulation_day < self._vaccine_available_day:
            return
        if self._vaccine_efficacy <= 0.0:
            return
        for region_key, r in self.regions.items():
            if r.vaccination_rate <= 0.0 or r.susceptible_m <= 0.0:
                continue
            eff_e, _, _ = self._effective_params(region_key)
            rate = r.vaccination_rate * (0.4 + 0.6 * eff_e)   # weak systems roll out slower
            if any(ev.event_type.key == "populism" and ev.region_key == region_key
                   for ev in self.active_events):
                rate *= 0.3                                    # vaccine hesitancy
            daily = max(0.0, min(0.5, rate * self._vaccine_efficacy))
            if daily <= 0.0:
                continue
            S = r.susceptible_m
            for _ in range(DAYS_PER_TICK):
                moved = S * daily
                S -= moved
                r.vaccinated_m += moved
            r.susceptible_m = S

    def _seasonal_factor(self, lat: float) -> float:
        """Seasonal forcing of transmission. Temperate regions transmit more in
        their local winter; the effect is damped towards the equator and is half
        a year out of phase in the southern hemisphere. Amplitude is set per
        disease via the ``seasonality`` profile field (0 = no seasonality)."""
        amp = self._seasonality
        if amp <= 0.0:
            return 1.0
        if abs(lat) < 23.5:                       # tropics: weak, ~0 at the equator
            amp *= abs(lat) / 23.5
        peak_doy = 15.0 if lat >= 0.0 else 197.0  # mid-Jan (N) / mid-Jul (S) winter peak
        doy = self.simulation_day % 365
        return 1.0 + amp * math.cos(2.0 * math.pi * (doy - peak_doy) / 365.0)

    def _seir_waning(self) -> None:
        """Immunity wanes: recovered (R) and vaccinated (V) people slide back into
        the susceptible pool at rate 1/duration. This is what turns a single
        epidemic into recurrent COVID-style waves. Runs for every region (even
        those with no active infection) so post-epidemic regions re-accumulate
        susceptibles. Durations come from the disease profile; 0 = lifelong."""
        nat = (1.0 - math.exp(-DAYS_PER_TICK / self._immunity_days)
               ) if self._immunity_days > 0.0 else 0.0
        vac = (1.0 - math.exp(-DAYS_PER_TICK / self._vaccine_immunity_days)
               ) if self._vaccine_immunity_days > 0.0 else 0.0
        if nat <= 0.0 and vac <= 0.0:
            return
        for r in self.regions.values():
            if nat > 0.0 and r.recovered_m > 0.0:
                moved = r.recovered_m * nat
                r.recovered_m -= moved
                r.susceptible_m += moved
            if vac > 0.0 and r.vaccinated_m > 0.0:
                moved = r.vaccinated_m * vac
                r.vaccinated_m -= moved
                r.susceptible_m += moved

    def _seir_intra_step(self) -> None:
        """Advance SEIR dynamics inside every region for DAYS_PER_TICK days (RK4).

        Effective β is reduced by healthcare (isolation capacity) and worsened
        by poor sanitation (environmental transmission routes).
        """
        for region_key, r in self.regions.items():
            if r.infectious_m <= 0.0 and r.exposed_m <= 0.0:
                continue
            N = r.population_m
            if N <= 0:
                continue
            eff_e, eff_c, _ = self._effective_params(region_key)
            # Healthcare reduces effective transmission via isolation & treatment
            # Sanitation modulates environmental (faecal-oral, fomite) routes
            beta = (r.r0 / r.infectious_days) * (1.0 - eff_e * 0.55) * (1.0 + (1.0 - eff_c) * 0.25)
            beta *= self._seasonal_factor(r.lat)   # winter raises / summer lowers transmission
            # Behavioural NPI: as the local outbreak grows, people spontaneously
            # reduce contacts (masks, distancing) before any formal mandate. This
            # flattens and delays the peak and is the main reason the previous
            # deterministic SEIR peaked implausibly early.
            i_frac = r.infectious_m / N
            npi = 1.0 / (1.0 + 18.0 * i_frac) if self._behaviour_response else 1.0
            ev_keys = {e.event_type.key for e in self.active_events
                       if e.region_key == region_key}
            if "stabilization" in ev_keys:   # National Quarantine: formal lockdown
                npi *= 0.5
            if "populism" in ev_keys:         # anti-vax / distrust: weaker adherence
                npi = min(1.0, npi * 1.25)
            beta = max(0.01, beta * npi)
            sigma = 1.0 / max(1.0, r.incubation_days)
            gamma = 1.0 / max(1.0, r.infectious_days)
            S, E, I, R = r.susceptible_m, r.exposed_m, r.infectious_m, r.recovered_m
            for _ in range(DAYS_PER_TICK):
                S, E, I, R = _rk4_seir_day(S, E, I, R, beta, sigma, gamma, N)
            r.susceptible_m, r.exposed_m = S, E
            r.infectious_m,  r.recovered_m = I, R

    def _seir_agent_policy(self) -> None:
        """ABM-style autonomous policy response based on each region's SEIR state.

        Regions self-regulate border openness in response to their outbreak level,
        making them true agents rather than passive nodes in the spread model.
        Mirrors real-world NPIs: lockdowns when outbreaks surge, reopening as they
        subside.
        """
        for region_key, r in self.regions.items():
            if r.population_m <= 0:
                continue
            i_frac = r.infectious_m / r.population_m
            if i_frac > 0.02:
                # >2% infectious: autonomous border tightening (NPI)
                r.border_openness = max(0.08, round(r.border_openness - 0.04 * TICK_SCALE, 3))
                # Governance boost from crisis mobilisation
                r.stability = min(1.0, round(r.stability + 0.002 * TICK_SCALE, 4))
            elif i_frac < 0.001 and r.border_openness < 0.75:
                # Outbreak under control: gradual reopening
                r.border_openness = min(0.85, round(r.border_openness + 0.008 * TICK_SCALE, 3))

    def _seir_baseline_travel(self) -> None:
        """Spread disease via airline travel corridors regardless of crisis pressure.

        Uses travel_rates.json (from fetch_openflights) as daily passenger fractions.
        Infectious and exposed travelers arriving in a new region expose its susceptibles,
        modelling the real-world mechanism by which epidemics jump borders before any
        crisis-driven migration pressure exists.
        """
        if not self._travel_rates:
            return
        for src_key, rates in self._travel_rates.items():
            src = self.regions.get(src_key)
            if src is None or src.population_m <= 0:
                continue
            if src.infectious_m <= 0.0 and src.exposed_m <= 0.0:
                continue
            i_frac = src.infectious_m / src.population_m
            e_frac = src.exposed_m / src.population_m
            for tgt_key, daily_rate in rates.items():
                tgt = self.regions.get(tgt_key)
                if tgt is None or tgt.population_m <= 0 or tgt.susceptible_m <= 0:
                    continue
                # Passengers per tick who are infectious or exposed
                travelers_m = src.population_m * daily_rate * DAYS_PER_TICK
                imported_i = travelers_m * i_frac
                imported_e = travelers_m * e_frac
                # Infectious travelers transmit to susceptibles at destination
                # (rate proportional to destination susceptibility)
                s_frac_tgt = tgt.susceptible_m / tgt.population_m
                new_exposures = min(
                    tgt.susceptible_m,
                    (imported_i + imported_e * 0.5) * s_frac_tgt,
                )
                tgt.exposed_m     = min(tgt.population_m, tgt.exposed_m + new_exposures)
                tgt.susceptible_m = max(0.0, tgt.susceptible_m - new_exposures)

    def _rebuild_dot_cache(self) -> None:
        self.dot_cache.clear()
        for key, region in self.regions.items():
            count = max(1, min(80, int(round(region.population_m / 35))))
            radius = 16 + math.sqrt(count) * 5.5
            dots: list[DotPoint] = []
            for i in range(count):
                angle = i * 137.5 * math.pi / 180
                r = radius * math.sqrt((i + 0.5) / count)
                dots.append((
                    region.x + math.cos(angle) * r,
                    region.y + math.sin(angle) * r * 0.72,
                    region.color,
                ))
            self.dot_cache[key] = dots


# ------------------------------------------------------------------
# Module-level helpers
# ------------------------------------------------------------------

def _load_regions(path: Path) -> dict[str, Region]:
    """Load regions from JSON, computing pixel (x, y) from lon/lat at runtime
    so the positions always match the current MAP_WIDTH / WINDOW_HEIGHT."""
    import simulation.config as _cfg  # late import — values may have been patched
    lat_span = _cfg.MAP_LAT_MAX - _cfg.MAP_LAT_MIN

    with path.open(encoding="utf-8") as fh:
        raw: dict[str, dict] = json.load(fh)

    result: dict[str, Region] = {}
    for key, data in raw.items():
        if key.startswith("_"):
            continue
        d = {k: v for k, v in data.items() if k in _REGION_FIELDS}
        # Always derive pixel position from geographic coordinates
        if "lon" in data and "lat" in data:
            d["x"] = (data["lon"] + 180.0) / 360.0 * _cfg.MAP_WIDTH
            d["y"] = (_cfg.MAP_LAT_MAX - data["lat"]) / lat_span * _cfg.WINDOW_HEIGHT
        result[key] = Region(**d)
    return result


def _distance(a: Region, b: Region) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)
