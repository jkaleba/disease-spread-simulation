"""
Fetch OpenFlights route data and compute inter-regional daily travel rates.

Run once:  python -m simulation.data.fetch_openflights
Output:    simulation/data/travel_rates.json

Travel rate[A][B] = fraction of region A's population that travels to B per day.
Used by the engine as a baseline disease-spread pathway independent of crisis flows.
"""

from __future__ import annotations

import csv
import io
import json
import math
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]

_AIRPORTS_URL = (
    "https://raw.githubusercontent.com/jpatokal/openflights/master/data/airports.dat"
)
_ROUTES_URL = (
    "https://raw.githubusercontent.com/jpatokal/openflights/master/data/routes.dat"
)

# --------------------------------------------------------------------------
# Country → macro-region mapping  (same 15 regions as the simulation)
# --------------------------------------------------------------------------
COUNTRY_REGION: dict[str, str] = {
    # USA
    "United States": "USA",
    # Canada
    "Canada": "Canada",
    # Latin America
    "Mexico": "Latin America", "Brazil": "Latin America",
    "Argentina": "Latin America", "Colombia": "Latin America",
    "Chile": "Latin America", "Peru": "Latin America",
    "Venezuela": "Latin America", "Ecuador": "Latin America",
    "Bolivia": "Latin America", "Paraguay": "Latin America",
    "Uruguay": "Latin America", "Guatemala": "Latin America",
    "Honduras": "Latin America", "El Salvador": "Latin America",
    "Nicaragua": "Latin America", "Costa Rica": "Latin America",
    "Panama": "Latin America", "Dominican Republic": "Latin America",
    "Cuba": "Latin America", "Haiti": "Latin America",
    "Jamaica": "Latin America", "Trinidad and Tobago": "Latin America",
    "Guyana": "Latin America", "Suriname": "Latin America",
    "Belize": "Latin America", "Puerto Rico": "Latin America",
    # Western Europe
    "Germany": "Western Europe", "France": "Western Europe",
    "United Kingdom": "Western Europe", "Italy": "Western Europe",
    "Spain": "Western Europe", "Netherlands": "Western Europe",
    "Belgium": "Western Europe", "Switzerland": "Western Europe",
    "Austria": "Western Europe", "Sweden": "Western Europe",
    "Norway": "Western Europe", "Denmark": "Western Europe",
    "Finland": "Western Europe", "Ireland": "Western Europe",
    "Portugal": "Western Europe", "Greece": "Western Europe",
    "Luxembourg": "Western Europe", "Iceland": "Western Europe",
    "Malta": "Western Europe", "Cyprus": "Western Europe",
    # Eastern Europe
    "Poland": "Eastern Europe", "Czech Republic": "Eastern Europe",
    "Czechia": "Eastern Europe", "Slovakia": "Eastern Europe",
    "Hungary": "Eastern Europe", "Romania": "Eastern Europe",
    "Bulgaria": "Eastern Europe", "Croatia": "Eastern Europe",
    "Slovenia": "Eastern Europe", "Serbia": "Eastern Europe",
    "Bosnia and Herzegovina": "Eastern Europe",
    "North Macedonia": "Eastern Europe", "Albania": "Eastern Europe",
    "Montenegro": "Eastern Europe", "Ukraine": "Eastern Europe",
    "Moldova": "Eastern Europe", "Belarus": "Eastern Europe",
    "Lithuania": "Eastern Europe", "Latvia": "Eastern Europe",
    "Estonia": "Eastern Europe", "Kosovo": "Eastern Europe",
    # Russia
    "Russia": "Russia",
    # North Africa
    "Egypt": "North Africa", "Algeria": "North Africa",
    "Morocco": "North Africa", "Libya": "North Africa",
    "Tunisia": "North Africa", "Sudan": "North Africa",
    # Sub-Saharan Africa
    "Nigeria": "Sub-Saharan Africa", "Ethiopia": "Sub-Saharan Africa",
    "Democratic Republic of the Congo": "Sub-Saharan Africa",
    "Tanzania": "Sub-Saharan Africa", "Kenya": "Sub-Saharan Africa",
    "Uganda": "Sub-Saharan Africa", "Mozambique": "Sub-Saharan Africa",
    "Ghana": "Sub-Saharan Africa", "Ivory Coast": "Sub-Saharan Africa",
    "Cameroon": "Sub-Saharan Africa", "Niger": "Sub-Saharan Africa",
    "Madagascar": "Sub-Saharan Africa", "Burkina Faso": "Sub-Saharan Africa",
    "Mali": "Sub-Saharan Africa", "Senegal": "Sub-Saharan Africa",
    "Guinea": "Sub-Saharan Africa", "Chad": "Sub-Saharan Africa",
    "Zambia": "Sub-Saharan Africa", "Zimbabwe": "Sub-Saharan Africa",
    "South Africa": "Sub-Saharan Africa", "Malawi": "Sub-Saharan Africa",
    "Somalia": "Sub-Saharan Africa", "Angola": "Sub-Saharan Africa",
    "Central African Republic": "Sub-Saharan Africa",
    "South Sudan": "Sub-Saharan Africa", "Rwanda": "Sub-Saharan Africa",
    "Burundi": "Sub-Saharan Africa", "Benin": "Sub-Saharan Africa",
    "Togo": "Sub-Saharan Africa", "Sierra Leone": "Sub-Saharan Africa",
    "Liberia": "Sub-Saharan Africa", "Mauritania": "Sub-Saharan Africa",
    "Eritrea": "Sub-Saharan Africa", "Botswana": "Sub-Saharan Africa",
    "Namibia": "Sub-Saharan Africa", "Gabon": "Sub-Saharan Africa",
    "Lesotho": "Sub-Saharan Africa", "Gambia": "Sub-Saharan Africa",
    "Guinea-Bissau": "Sub-Saharan Africa", "Eswatini": "Sub-Saharan Africa",
    "Djibouti": "Sub-Saharan Africa", "Comoros": "Sub-Saharan Africa",
    "Cape Verde": "Sub-Saharan Africa", "Sao Tome and Principe": "Sub-Saharan Africa",
    "Seychelles": "Sub-Saharan Africa", "Mauritius": "Sub-Saharan Africa",
    # Middle East
    "Saudi Arabia": "Middle East", "Iraq": "Middle East",
    "Yemen": "Middle East", "Syria": "Middle East",
    "Jordan": "Middle East", "Israel": "Middle East",
    "Lebanon": "Middle East", "Kuwait": "Middle East",
    "United Arab Emirates": "Middle East", "Qatar": "Middle East",
    "Bahrain": "Middle East", "Oman": "Middle East",
    "Iran": "Middle East", "Turkey": "Middle East",
    "Palestine": "Middle East",
    # Central Asia
    "Kazakhstan": "Central Asia", "Uzbekistan": "Central Asia",
    "Turkmenistan": "Central Asia", "Tajikistan": "Central Asia",
    "Kyrgyzstan": "Central Asia", "Afghanistan": "Central Asia",
    "Azerbaijan": "Central Asia", "Georgia": "Central Asia",
    "Armenia": "Central Asia",
    # South Asia
    "India": "South Asia", "Pakistan": "South Asia",
    "Bangladesh": "South Asia", "Nepal": "South Asia",
    "Sri Lanka": "South Asia", "Bhutan": "South Asia",
    "Maldives": "South Asia",
    # Southeast Asia
    "Indonesia": "Southeast Asia", "Philippines": "Southeast Asia",
    "Vietnam": "Southeast Asia", "Thailand": "Southeast Asia",
    "Malaysia": "Southeast Asia", "Myanmar": "Southeast Asia",
    "Cambodia": "Southeast Asia", "Laos": "Southeast Asia",
    "Singapore": "Southeast Asia", "Timor-Leste": "Southeast Asia",
    "Brunei": "Southeast Asia",
    # China
    "China": "China", "Hong Kong": "China", "Macau": "China",
    "Taiwan": "China",
    # Japan Korea
    "Japan": "Japan Korea", "South Korea": "Japan Korea",
    "North Korea": "Japan Korea",
    # Oceania
    "Australia": "Oceania", "New Zealand": "Oceania",
    "Papua New Guinea": "Oceania", "Fiji": "Oceania",
    "Solomon Islands": "Oceania", "Vanuatu": "Oceania",
    "Samoa": "Oceania", "Tonga": "Oceania",
}

# Baseline passengers per route per day (ICAO avg pre-COVID for international routes)
_PASSENGERS_PER_ROUTE_PER_DAY = 300


def _fetch_text(url: str) -> str:
    print(f"Downloading {url} ...")
    with urllib.request.urlopen(url, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _build_airport_region(airports_csv: str) -> dict[str, str]:
    """Return airport_id (or IATA code) → region_key mapping."""
    result: dict[str, str] = {}
    reader = csv.reader(io.StringIO(airports_csv))
    for row in reader:
        if len(row) < 8:
            continue
        airport_id = row[0].strip()
        country = row[3].strip().strip('"')
        iata = row[4].strip().strip('"')
        region = COUNTRY_REGION.get(country)
        if region and airport_id:
            result[airport_id] = region
        if region and iata and iata != "\\N":
            result[iata] = region
    return result


def _count_routes(
    routes_csv: str,
    airport_region: dict[str, str],
) -> dict[tuple[str, str], int]:
    """Count OpenFlights routes between each pair of macro-regions."""
    counts: dict[tuple[str, str], int] = {}
    reader = csv.reader(io.StringIO(routes_csv))
    for row in reader:
        if len(row) < 5:
            continue
        src_iata = row[2].strip()
        src_id   = row[3].strip()
        dst_iata = row[4].strip()
        dst_id   = row[5].strip() if len(row) > 5 else ""

        src_region = airport_region.get(src_iata) or airport_region.get(src_id)
        dst_region = airport_region.get(dst_iata) or airport_region.get(dst_id)

        if src_region and dst_region and src_region != dst_region:
            key = (src_region, dst_region)
            counts[key] = counts.get(key, 0) + 1
    return counts


def build_travel_rates(output_path: Path) -> None:
    airports_csv = _fetch_text(_AIRPORTS_URL)
    routes_csv   = _fetch_text(_ROUTES_URL)

    airport_region = _build_airport_region(airports_csv)
    print(f"Mapped {len(airport_region)} airports to regions.")

    route_counts = _count_routes(routes_csv, airport_region)
    print(f"Found {sum(route_counts.values())} inter-regional routes across "
          f"{len(route_counts)} corridor pairs.")

    # Region populations (millions) — used to normalize passengers → travel rate.
    # Values mirror regions.json; updated by World Bank fetch if available.
    region_pop: dict[str, float] = {
        "USA": 335, "Canada": 38, "Latin America": 665,
        "Western Europe": 400, "Eastern Europe": 180, "Russia": 145,
        "North Africa": 250, "Sub-Saharan Africa": 1100, "Middle East": 380,
        "Central Asia": 75, "South Asia": 1990, "Southeast Asia": 680,
        "China": 1420, "Japan Korea": 180, "Oceania": 46,
    }

    # Try to load real populations from calibrated data if available
    calibrated = output_path.parent / "regions_calibrated.json"
    if calibrated.exists():
        with calibrated.open(encoding="utf-8") as fh:
            cal = json.load(fh)
        for rk in region_pop:
            if rk in cal and "population_m" in cal[rk]:
                region_pop[rk] = cal[rk]["population_m"]

    rates: dict[str, dict[str, float]] = {}
    for (src, dst), n_routes in route_counts.items():
        pop = region_pop.get(src, 500)
        # passengers per day = routes × passengers/route/day
        passengers_per_day = n_routes * _PASSENGERS_PER_ROUTE_PER_DAY
        rate = passengers_per_day / (pop * 1e6)
        rates.setdefault(src, {})[dst] = round(rate, 8)
        print(f"  {src:20s} -> {dst:20s}: {n_routes:4d} routes  "
              f"{passengers_per_day:7,.0f} pax/day  rate={rate:.2e}")

    with output_path.open("w", encoding="utf-8") as fh:
        json.dump(rates, fh, indent=2, ensure_ascii=False)
    print(f"\nWrote {output_path}")


if __name__ == "__main__":
    _here = Path(__file__).parent
    build_travel_rates(_here / "travel_rates.json")
