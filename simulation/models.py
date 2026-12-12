"""Domain models: Region, InfectionFlow, and transmission-type colour map."""

from __future__ import annotations

import random
from dataclasses import dataclass, field

# Visual colour per transmission type (used by renderer)
TRANSMISSION_COLORS: dict[str, str] = {
    "forced":   "#e63946",   # red  — outbreak driven (conflict / collapse)
    "airborne": "#4895ef",   # blue — standard airborne spread
    "contact":  "#ffd166",   # gold — contact/travel-based transmission
}


@dataclass
class Region:
    name: str
    x: float
    y: float
    population_m: float
    economy: float       # healthcare capacity (0=collapse … 1=excellent)
    climate: float       # sanitation / environmental conditions
    stability: float     # crisis-management governance
    color: str
    neighbors: list[str]
    # --- new fields (all optional with defaults so existing JSON keeps working) ---
    border_openness: float = 1.0     # 0 = full lockdown, 1 = no restrictions
    youth_ratio: float = 0.45        # fraction of population under ~30
    carrying_capacity_m: float = 0.0 # sustainable population (0 = uncapped)
    gini: float = 0.38               # socioeconomic inequality 0=equal … 1=extreme
    lat: float = 0.0
    lon: float = 0.0
    # --- runtime accumulators (reset each tick) ---
    incoming: float = 0.0
    outgoing: float = 0.0
    remittances_boost: float = 0.0   # economy boost from aid/supplies this tick
    # ── SEIR compartments (millions of people) ──────────────────────────
    susceptible_m:   float = 0.0
    exposed_m:       float = 0.0
    infectious_m:    float = 0.0
    recovered_m:     float = 0.0
    vaccinated_m:    float = 0.0
    vaccination_rate: float = 0.0   # daily fraction of S vaccinated (0 = no programme)
    # ── Per-region epidemiological parameters (overridable by scenarios) ─
    r0:              float = 2.5    # basic reproduction number
    incubation_days: float = 5.0    # E→I rate: σ = 1/incubation_days
    infectious_days: float = 10.0   # I→R rate: γ = 1/infectious_days

    @property
    def attractiveness(self) -> float:
        """Base disease-resistance score (before event effects)."""
        return self.economy * 0.45 + self.climate * 0.20 + self.stability * 0.35

    @property
    def infectious_fraction(self) -> float:
        """Fraction of population currently infectious (0–1)."""
        return self.infectious_m / self.population_m if self.population_m > 0 else 0.0


@dataclass
class InfectionFlow:
    """An animated stream of infection spreading between two regions."""

    source: str
    target: str
    people_m: float
    duration: float
    transmission_type: str = "airborne"   # "forced" | "airborne" | "contact"
    age: float = 0.0
    jitter: float = field(default_factory=lambda: random.uniform(-12.0, 12.0))

    @property
    def progress(self) -> float:
        return min(1.0, self.age / self.duration if self.duration else 1.0)
