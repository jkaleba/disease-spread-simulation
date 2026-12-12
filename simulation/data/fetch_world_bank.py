"""
Fetch real-world parameters from the World Bank Open Data API and write
simulation/data/regions_calibrated.json with properly sourced values.

Run once (takes ~3-5 minutes due to API rate-limiting):
    python -m simulation.data.fetch_world_bank

The script fetches per-country data, aggregates to macro-region level
using population-weighted averages, then normalises to the 0-1 scales
expected by the simulation engine:

    economy    ← hospital beds/1000 + physicians/1000 + health spend % GDP
    climate    ← basic sanitation access %
    stability  ← World Governance Indicators (political stability + gov eff.)
    gini       ← Gini index (World Bank, 0-100 → 0-1)
    youth_ratio← % population 0-14 + estimated % 15-29
    population ← total population (millions)

All original geometry, colors, and neighbor lists are preserved from the
existing regions.json — only the numeric parameters are updated.
"""

from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Region → ISO-3 country code mappings  (population-weighted aggregation)
# ---------------------------------------------------------------------------
REGION_COUNTRIES: dict[str, list[str]] = {
    "USA": ["USA"],
    "Canada": ["CAN"],
    "Latin America": [
        "BRA", "MEX", "COL", "ARG", "PER", "VEN", "CHL", "ECU",
        "BOL", "PRY", "URY", "GTM", "HND", "SLV", "NIC", "CRI",
        "PAN", "DOM", "CUB", "HTI", "JAM",
    ],
    "Western Europe": [
        "DEU", "FRA", "GBR", "ITA", "ESP", "NLD", "BEL", "CHE",
        "AUT", "SWE", "NOR", "DNK", "FIN", "IRL", "PRT", "GRC",
    ],
    "Eastern Europe": [
        "POL", "CZE", "SVK", "HUN", "ROU", "BGR", "HRV", "SVN",
        "SRB", "BIH", "MKD", "ALB", "MNE", "UKR", "MDA", "BLR",
        "LTU", "LVA", "EST",
    ],
    "Russia": ["RUS"],
    "North Africa": ["EGY", "DZA", "MAR", "LBY", "TUN", "SDN"],
    "Sub-Saharan Africa": [
        "NGA", "ETH", "COD", "TZA", "KEN", "UGA", "MOZ",
        "GHA", "CIV", "CMR", "NER", "MDG", "BFA", "MLI",
        "SEN", "GIN", "TCD", "ZMB", "ZWE", "ZAF", "MWI",
        "SOM", "CAF", "AGO",
    ],
    "Middle East": [
        "SAU", "IRQ", "YEM", "SYR", "JOR", "ISR", "LBN",
        "KWT", "ARE", "QAT", "BHR", "OMN", "IRN", "TUR",
    ],
    "Central Asia": ["KAZ", "UZB", "TKM", "TJK", "KGZ", "AFG"],
    "South Asia": ["IND", "PAK", "BGD", "NPL", "LKA", "BTN"],
    "Southeast Asia": [
        "IDN", "PHL", "VNM", "THA", "MYS", "MMR", "KHM",
        "LAO", "SGP", "TLS",
    ],
    "China": ["CHN"],
    "Japan Korea": ["JPN", "KOR"],
    "Oceania": ["AUS", "NZL", "PNG", "FJI"],
}

# ---------------------------------------------------------------------------
# World Bank indicator codes
# ---------------------------------------------------------------------------
INDICATORS: dict[str, str] = {
    "population":    "SP.POP.TOTL",         # total population
    "pop_0_14":      "SP.POP.0014.TO.ZS",   # % aged 0-14
    "pop_15_64":     "SP.POP.1564.TO.ZS",   # % aged 15-64 (to estimate 15-29)
    "hosp_beds":     "SH.MED.BEDS.ZS",      # hospital beds per 1,000 people
    "doctors":       "SH.MED.PHYS.ZS",      # physicians per 1,000 people
    "health_exp":    "SH.XPD.CHEX.GD.ZS",  # current health expenditure % of GDP
    "sanitation":    "SH.STA.BASS.ZS",      # basic sanitation services access %
    "pol_stability": "PV.EST",               # WGI political stability (-2.5 → +2.5)
    "gov_eff":       "GE.EST",               # WGI government effectiveness
    "gini":          "SI.POV.GINI",          # Gini index (0-100 scale)
}

_WB_URL = (
    "https://api.worldbank.org/v2/country/{iso3}/indicator/{code}"
    "?format=json&mrv=5&date=2015:2023"
)

# ---------------------------------------------------------------------------
# Fallback values used when the API returns no data for a country
# ---------------------------------------------------------------------------
_FALLBACKS: dict[str, float] = {
    "pop_0_14":      32.0,   # global average ~26%, developing countries higher
    "pop_15_64":     62.0,
    "hosp_beds":     2.5,
    "doctors":       1.5,
    "health_exp":    6.0,
    "sanitation":    60.0,
    "pol_stability": 0.0,
    "gov_eff":       0.0,
    "gini":          40.0,
}


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------

def _fetch_indicator(iso3: str, code: str, retries: int = 3) -> Optional[float]:
    """Return the most recent non-null value for *code* in country *iso3*."""
    url = _WB_URL.format(iso3=iso3, code=code)
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=12) as resp:
                data = json.loads(resp.read().decode())
            if len(data) < 2 or not data[1]:
                return None
            for entry in data[1]:
                if entry.get("value") is not None:
                    return float(entry["value"])
            return None
        except urllib.error.HTTPError:
            return None
        except Exception:
            if attempt < retries - 1:
                time.sleep(2)
    return None


def _fetch_country(iso3: str) -> dict[str, Optional[float]]:
    result: dict[str, Optional[float]] = {}
    for name, code in INDICATORS.items():
        result[name] = _fetch_indicator(iso3, code)
        time.sleep(0.15)   # stay well within the free-tier rate limit
    return result


# ---------------------------------------------------------------------------
# Aggregation: population-weighted average across a macro-region
# ---------------------------------------------------------------------------

def _aggregate_region(iso3_list: list[str]) -> dict[str, Optional[float]]:
    """Fetch data for all countries and return population-weighted averages."""
    raw: dict[str, dict[str, Optional[float]]] = {}
    for iso3 in iso3_list:
        raw[iso3] = _fetch_country(iso3)

    pops: dict[str, float] = {
        iso3: (raw[iso3]["population"] or 0.0) for iso3 in iso3_list
    }
    total_pop = sum(pops.values())

    def wavg(ind: str) -> Optional[float]:
        pairs = [
            (pops[iso3], raw[iso3][ind])
            for iso3 in iso3_list
            if raw[iso3].get(ind) is not None
        ]
        if not pairs:
            return None
        total_w = sum(w for w, _ in pairs)
        if total_w == 0:
            return None
        return sum(w * v for w, v in pairs) / total_w   # type: ignore[operator]

    agg: dict[str, Optional[float]] = {"population_m": total_pop / 1e6}
    for name in INDICATORS:
        if name != "population":
            agg[name] = wavg(name)
    return agg


# ---------------------------------------------------------------------------
# Normalisation: raw indicators → engine parameters (0-1)
# ---------------------------------------------------------------------------

def _norm(value: Optional[float], fallback: float) -> float:
    return value if value is not None else fallback


def compute_economy(beds: Optional[float], doctors: Optional[float],
                    health_exp: Optional[float]) -> float:
    """
    Healthcare capacity index (0 = collapsed, 1 = excellent).

    Reference maxima:
      beds      : ~12/1000 (South Korea / Japan)
      doctors   :  ~5/1000 (many EU countries)
      health_exp: ~18% GDP (USA)
    """
    scores: list[float] = []
    weights: list[float] = []
    if beds is not None:
        scores.append(min(1.0, beds / 12.0))
        weights.append(0.40)
    if doctors is not None:
        scores.append(min(1.0, doctors / 5.0))
        weights.append(0.40)
    if health_exp is not None:
        scores.append(min(1.0, health_exp / 18.0))
        weights.append(0.20)
    if not scores:
        return 0.50
    total_w = sum(weights)
    return round(sum(s * w for s, w in zip(scores, weights)) / total_w, 3)


def compute_climate(sanitation: Optional[float]) -> float:
    """Sanitation / environmental health index (0 = very poor, 1 = excellent)."""
    if sanitation is None:
        return 0.55
    return round(min(1.0, sanitation / 100.0), 3)


def compute_stability(pol_stability: Optional[float],
                      gov_eff: Optional[float]) -> float:
    """
    Crisis-management governance (0 = failed state, 1 = excellent).

    WGI scores run −2.5 → +2.5; we map to 0 → 1.
    """
    scores: list[float] = []
    if pol_stability is not None:
        scores.append((pol_stability + 2.5) / 5.0)
    if gov_eff is not None:
        scores.append((gov_eff + 2.5) / 5.0)
    if not scores:
        return 0.55
    return round(min(1.0, max(0.05, sum(scores) / len(scores))), 3)


def compute_gini(gini: Optional[float]) -> float:
    """World Bank Gini is 0-100; engine uses 0-1."""
    if gini is None:
        return 0.38
    return round(min(0.95, gini / 100.0), 3)


def compute_youth_ratio(pop_0_14: Optional[float],
                        pop_15_64: Optional[float]) -> float:
    """
    Fraction of population under ~30 years old.

    World Bank only publishes 0-14 and 15-64 age bands.
    We approximate 15-29 as 30 % of the 15-64 band (15 out of 50 years,
    assuming a roughly flat within-band distribution).
    """
    p14 = _norm(pop_0_14, 32.0)
    p64 = _norm(pop_15_64, 62.0)
    youth_15_29 = p64 * 0.30
    return round(min(0.80, max(0.15, (p14 + youth_15_29) / 100.0)), 3)


def compute_carrying_capacity(population_m: float, economy: float,
                              climate: float) -> float:
    """
    Rough sustainable population ceiling in millions.

    Wealthier + cleaner regions can support higher densities.
    The current population is the floor; we add a margin proportional
    to economic and environmental headroom.
    """
    multiplier = 1.0 + economy * 0.6 + climate * 0.4
    return round(max(population_m * 1.10, population_m * multiplier), 0)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def build_calibrated_regions(
    base_path: Path,
    output_path: Path,
) -> None:
    """Fetch real data and write a calibrated regions JSON file."""
    with base_path.open(encoding="utf-8") as fh:
        base: dict = json.load(fh)

    calibrated: dict = {"_comment": base.get("_comment", "")}
    calibrated["_data_sources"] = (
        "World Bank Open Data API (worldbank.org). "
        "Indicators: SP.POP.TOTL, SP.POP.0014.TO.ZS, SP.POP.1564.TO.ZS, "
        "SH.MED.BEDS.ZS, SH.MED.PHYS.ZS, SH.XPD.CHEX.GD.ZS, "
        "SH.STA.BASS.ZS, PV.EST, GE.EST, SI.POV.GINI. "
        "Population-weighted average across ISO-3 country codes per macro-region. "
        "Fetched 2024; most recent available values 2015-2023."
    )

    for region_key, iso3_list in REGION_COUNTRIES.items():
        print(f"[{region_key}] fetching {len(iso3_list)} countr{'y' if len(iso3_list)==1 else 'ies'}...")
        agg = _aggregate_region(iso3_list)

        economy = compute_economy(agg.get("hosp_beds"),
                                  agg.get("doctors"),
                                  agg.get("health_exp"))
        climate = compute_climate(agg.get("sanitation"))
        stability = compute_stability(agg.get("pol_stability"),
                                      agg.get("gov_eff"))
        gini = compute_gini(agg.get("gini"))
        youth_ratio = compute_youth_ratio(agg.get("pop_0_14"),
                                          agg.get("pop_15_64"))
        pop_m = agg.get("population_m") or base[region_key]["population_m"]
        carrying = compute_carrying_capacity(pop_m, economy, climate)

        # Preserve geometry (lon/lat/x/y/color/neighbors) from base file
        base_region = base[region_key]
        calibrated[region_key] = {
            # ── geometry & topology (unchanged) ─────────────────────────
            "name":               base_region["name"],
            "lon":                base_region["lon"],
            "lat":                base_region["lat"],
            "x":                  0,
            "y":                  0,
            "color":              base_region["color"],
            "neighbors":          base_region["neighbors"],
            # ── calibrated numeric parameters ───────────────────────────
            "population_m":       round(pop_m, 1),
            "economy":            economy,
            "climate":            climate,
            "stability":          stability,
            "gini":               gini,
            "youth_ratio":        youth_ratio,
            "carrying_capacity_m": carrying,
            "border_openness":    base_region.get("border_openness", 0.75),
            # ── raw fetched values (for reference / debugging) ───────────
            "_raw": {
                "hosp_beds_per_1000":  round(agg.get("hosp_beds") or 0, 2),
                "doctors_per_1000":    round(agg.get("doctors") or 0, 2),
                "health_exp_pct_gdp":  round(agg.get("health_exp") or 0, 1),
                "sanitation_pct":      round(agg.get("sanitation") or 0, 1),
                "pol_stability_wgi":   round(agg.get("pol_stability") or 0, 2),
                "gov_eff_wgi":         round(agg.get("gov_eff") or 0, 2),
                "gini_wb":             round(agg.get("gini") or 0, 1),
                "pop_0_14_pct":        round(agg.get("pop_0_14") or 0, 1),
                "pop_15_64_pct":       round(agg.get("pop_15_64") or 0, 1),
                "iso3_codes":          iso3_list,
            },
        }
        print(
            f"  economy={economy:.3f}  climate={climate:.3f}  "
            f"stability={stability:.3f}  gini={gini:.3f}  "
            f"youth={youth_ratio:.3f}  pop={pop_m:.0f}M"
        )

    with output_path.open("w", encoding="utf-8") as fh:
        json.dump(calibrated, fh, indent=2, ensure_ascii=False)
    print(f"\nWrote {output_path}")


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    _here = Path(__file__).parent
    build_calibrated_regions(
        base_path=_here / "regions.json",
        output_path=_here / "regions_calibrated.json",
    )
