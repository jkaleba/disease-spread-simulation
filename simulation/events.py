"""Event types and active-event dataclass for the disease spread simulation."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class EventType:
    key: str
    name: str            # Polish display name
    tag: str             # short badge label shown on the map
    probability: float   # base chance per tick per region (0 = condition-only)
    min_days: int
    max_days: int
    economy_delta: float
    climate_delta: float
    stability_delta: float
    color: str
    # Keys of events that cannot coexist in the same region (symmetric).
    conflicts: frozenset[str] = field(default_factory=frozenset)


@dataclass
class ActiveEvent:
    event_type: EventType
    region_key: str
    start_day: int
    end_day: int


# ---------------------------------------------------------------------------
# Event catalogue
# ---------------------------------------------------------------------------
# Probability is per-region per-tick (1 tick = 15 sim-days).
# The engine applies conditional bonuses on top of the base probability, so
# chains like drought → famine → epidemic emerge naturally.
# ---------------------------------------------------------------------------

EVENT_TYPES: list[EventType] = [

    # ── Conflict / Violence ────────────────────────────────────────────────
    EventType(
        key="war",
        name="Konflikt Zbrojny",
        tag="KONFLIKT",
        probability=0.003,
        min_days=300, max_days=720,
        economy_delta=-0.25, climate_delta=0.00, stability_delta=-0.40,
        color="#e63946",
        conflicts=frozenset({"boom", "stabilization"}),
    ),
    EventType(
        key="revolution",
        name="Rewolucja",
        tag="PRZEWRÓT",
        probability=0.002,
        min_days=60, max_days=180,
        economy_delta=-0.10, climate_delta=0.00, stability_delta=-0.50,
        color="#ff006e",
        conflicts=frozenset({"boom", "stabilization"}),
    ),
    EventType(
        # Follows revolution or prolonged war. Borders close aggressively.
        # While active: border_openness erodes each tick (_apply_dictatorship).
        key="dictatorship",
        name="Zapaść Systemu Zdrowia",
        tag="ZAPAŚĆ",
        probability=0.002,
        min_days=540, max_days=2160,
        economy_delta=-0.12, climate_delta=0.00, stability_delta=-0.25,
        color="#2d3436",
        conflicts=frozenset({"boom", "stabilization"}),
    ),
    EventType(
        # Requires war or dictatorship to be likely. Causes mass mortality.
        # Handled in _apply_genocide.
        key="genocide",
        name="Masakra Ludności",
        tag="MASAKRA",
        probability=0.0003,
        min_days=60, max_days=300,
        economy_delta=-0.20, climate_delta=0.00, stability_delta=-0.45,
        color="#6d0000",
        conflicts=frozenset({"boom", "stabilization"}),
    ),

    # ── Economic / Healthcare ──────────────────────────────────────────────
    EventType(
        key="crisis",
        name="Kryzys Służby Zdrowia",
        tag="KRYZYS",
        probability=0.005,
        min_days=180, max_days=400,
        economy_delta=-0.30, climate_delta=0.00, stability_delta=-0.12,
        color="#f4a261",
        conflicts=frozenset({"boom"}),
    ),
    EventType(
        # Severe acute collapse. Global contagion via _apply_contagion.
        key="financial_crash",
        name="Krach Finansowania Zdrowia",
        tag="KRACH",
        probability=0.002,
        min_days=180, max_days=400,
        economy_delta=-0.28, climate_delta=0.00, stability_delta=-0.18,
        color="#d62828",
        conflicts=frozenset({"boom"}),
    ),
    EventType(
        # Sustained collapse. Gini rises each tick (_apply_hyperinflation).
        key="hyperinflation",
        name="Hiperinflacja",
        tag="INFLACJA",
        probability=0.002,
        min_days=180, max_days=540,
        economy_delta=-0.35, climate_delta=0.00, stability_delta=-0.15,
        color="#f8961e",
        conflicts=frozenset({"boom"}),
    ),
    EventType(
        key="boom",
        name="Przełom Medyczny",
        tag="PRZEŁOM",
        probability=0.005,
        min_days=150, max_days=330,
        economy_delta=+0.22, climate_delta=0.00, stability_delta=+0.05,
        color="#52b788",
        conflicts=frozenset({"war", "crisis", "epidemic", "revolution",
                              "famine", "populism", "financial_crash",
                              "hyperinflation", "genocide", "dictatorship"}),
    ),

    # ── Political / Public Health Policy ──────────────────────────────────
    EventType(
        key="stabilization",
        name="Kwarantanna Narodowa",
        tag="KWARANT.",
        probability=0.004,
        min_days=120, max_days=270,
        economy_delta=+0.05, climate_delta=0.00, stability_delta=+0.28,
        color="#90e0ef",
        conflicts=frozenset({"war", "revolution", "populism",
                              "dictatorship", "genocide"}),
    ),
    EventType(
        # Triggered by infection saturation + low stability.
        # While active: border_openness (containment) erodes each tick.
        key="populism",
        name="Ruch Antyszczepionkowy",
        tag="ANTY-VAX",
        probability=0.002,
        min_days=180, max_days=480,
        economy_delta=-0.06, climate_delta=0.00, stability_delta=-0.08,
        color="#e9c46a",
        conflicts=frozenset({"boom", "stabilization"}),
    ),
    EventType(
        # Short sharp disruption to critical health infrastructure.
        # Spreads to digitally connected (high-economy) neighbours.
        key="cyberattack",
        name="Cyberatak na Szpitale",
        tag="CYBER",
        probability=0.003,
        min_days=15, max_days=60,
        economy_delta=-0.18, climate_delta=0.00, stability_delta=-0.08,
        color="#00b894",
        conflicts=frozenset({"boom"}),
    ),

    # ── Health / Epidemiology ──────────────────────────────────────────────
    EventType(
        # Probability spikes when conflict, famine, or drought is active.
        key="epidemic",
        name="Ognisko Zakażeń",
        tag="OGNISKO",
        probability=0.003,
        min_days=150, max_days=360,
        economy_delta=-0.15, climate_delta=0.00, stability_delta=-0.18,
        color="#9b5de5",
        conflicts=frozenset({"boom"}),
    ),
    EventType(
        # Very rare spark, but spreads aggressively to neighbours each tick.
        # Causes direct population mortality (handled in _apply_pandemic_mortality).
        key="pandemic",
        name="Pandemia",
        tag="PANDEMIA",
        probability=0.00008,
        min_days=180, max_days=540,
        economy_delta=-0.18, climate_delta=0.00, stability_delta=-0.14,
        color="#b5179e",
        conflicts=frozenset({"boom", "stabilization"}),
    ),

    # ── Climate / Environment ──────────────────────────────────────────────
    EventType(
        key="disaster",
        name="Katastrofa Ekologiczna",
        tag="KATASTR.",
        probability=0.004,
        min_days=90, max_days=210,
        economy_delta=-0.12, climate_delta=-0.35, stability_delta=-0.05,
        color="#4cc9f0",
        conflicts=frozenset(),
    ),
    EventType(
        # Probability amplified by low sanitation, overpopulation.
        key="drought",
        name="Susza",
        tag="SUSZA",
        probability=0.004,
        min_days=90, max_days=240,
        economy_delta=-0.08, climate_delta=-0.18, stability_delta=-0.10,
        color="#ffd166",
        conflicts=frozenset(),
    ),
    EventType(
        # Short but acute: sanitation infrastructure destroyed.
        # Chains strongly into famine and epidemic.
        key="flood",
        name="Powódź",
        tag="POWÓDŹ",
        probability=0.004,
        min_days=30, max_days=90,
        economy_delta=-0.15, climate_delta=-0.10, stability_delta=-0.08,
        color="#0096c7",
        conflicts=frozenset(),
    ),
    EventType(
        # Amplified by drought and poor sanitation.
        key="wildfire",
        name="Pożary",
        tag="POŻARY",
        probability=0.004,
        min_days=30, max_days=120,
        economy_delta=-0.10, climate_delta=-0.22, stability_delta=-0.05,
        color="#ff6b35",
        conflicts=frozenset(),
    ),
    EventType(
        # Geological: sudden 1–5 % population mortality on first tick.
        # Handled in _apply_earthquake_shock.
        key="earthquake",
        name="Trzęsienie Ziemi",
        tag="TRZĘS.",
        probability=0.002,
        min_days=90, max_days=270,
        economy_delta=-0.22, climate_delta=0.00, stability_delta=-0.15,
        color="#8B6914",
        conflicts=frozenset(),
    ),
    EventType(
        # Geological: moderate mortality + ash cloud degrades neighbours' sanitation.
        # Handled in _apply_volcanic_climate.
        key="volcanic",
        name="Erupcja Wulkanu",
        tag="WULKAN",
        probability=0.001,
        min_days=120, max_days=360,
        economy_delta=-0.22, climate_delta=-0.40, stability_delta=-0.12,
        color="#ff4500",
        conflicts=frozenset(),
    ),
    EventType(
        # Triggered by disaster + drought + volcanic. Permanently drops
        # youth_ratio and sanitation each tick. Handled in _apply_env_sterilization.
        key="env_sterilization",
        name="Skażenie Środowiska",
        tag="SKAŻENIE",
        probability=0.001,
        min_days=600, max_days=1500,
        economy_delta=-0.08, climate_delta=-0.25, stability_delta=-0.05,
        color="#556b2f",
        conflicts=frozenset({"boom"}),
    ),
    EventType(
        # Triggered by drought + overpopulation. Weakens immune systems.
        key="famine",
        name="Głód i Niedobory",
        tag="GŁÓD",
        probability=0.001,
        min_days=120, max_days=300,
        economy_delta=-0.22, climate_delta=-0.05, stability_delta=-0.28,
        color="#e07a3c",
        conflicts=frozenset({"boom", "stabilization"}),
    ),

    # ── Condition-triggered (probability=0 → never random) ─────────────────
    EventType(
        key="overpopulation",
        name="Przeludnienie",
        tag="PRZELUDN.",
        probability=0.0,
        min_days=300, max_days=600,
        economy_delta=-0.12, climate_delta=-0.06, stability_delta=-0.15,
        color="#e07a3c",
        conflicts=frozenset(),
    ),
    EventType(
        key="demographic_crisis",
        name="Kryzys Demograficzny",
        tag="STAROŚĆ",
        probability=0.0,
        min_days=400, max_days=800,
        economy_delta=-0.14, climate_delta=0.00, stability_delta=-0.06,
        color="#c77dff",
        conflicts=frozenset({"boom"}),
    ),
]

# Fast lookup by key
EVENT_BY_KEY: dict[str, EventType] = {et.key: et for et in EVENT_TYPES}
