"""
COVID-19 validation tool — compares the F1 (baseline pandemic) simulation
against real Our World in Data case counts for 2020.

Usage:
    python tools/validate_covid.py [--plot]

Output:
    tools/covid_validation.csv     — per-region, per-tick comparison table
    tools/covid_validation.png     — time-series plot (if matplotlib available)

The script:
  1. Downloads OWID daily new-case data (filtered to ~50 key countries).
  2. Aggregates to the simulation's 15 macro-regions.
  3. Runs the F1 scenario seeded with a pandemic event in China/Southeast Asia
     at day 0 = 2020-01-01.
  4. Computes Pearson r, RMSE, and time-to-peak error per region.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import random
import sys
import urllib.request
from pathlib import Path

# Make sure the project root is on the path
sys.path.insert(0, str(Path(__file__).parent.parent))

from simulation.engine import SimulationEngine
from simulation.config import DAYS_PER_TICK

# ---------------------------------------------------------------------------
# OWID country → simulation macro-region
# ---------------------------------------------------------------------------
COUNTRY_REGION: dict[str, str] = {
    "United States": "USA",
    "Canada": "Canada",
    "Brazil": "Latin America", "Mexico": "Latin America", "Argentina": "Latin America",
    "Colombia": "Latin America", "Chile": "Latin America", "Peru": "Latin America",
    "Germany": "Western Europe", "France": "Western Europe", "United Kingdom": "Western Europe",
    "Italy": "Western Europe", "Spain": "Western Europe", "Netherlands": "Western Europe",
    "Sweden": "Western Europe", "Belgium": "Western Europe", "Switzerland": "Western Europe",
    "Portugal": "Western Europe", "Greece": "Western Europe", "Austria": "Western Europe",
    "Poland": "Eastern Europe", "Romania": "Eastern Europe", "Czech Republic": "Eastern Europe",
    "Hungary": "Eastern Europe", "Ukraine": "Eastern Europe", "Bulgaria": "Eastern Europe",
    "Russia": "Russia",
    "Egypt": "North Africa", "Algeria": "North Africa", "Morocco": "North Africa",
    "Nigeria": "Sub-Saharan Africa", "South Africa": "Sub-Saharan Africa",
    "Ethiopia": "Sub-Saharan Africa", "Kenya": "Sub-Saharan Africa",
    "Saudi Arabia": "Middle East", "United Arab Emirates": "Middle East",
    "Turkey": "Middle East", "Iran": "Middle East", "Iraq": "Middle East",
    "Israel": "Middle East", "Jordan": "Middle East",
    "Kazakhstan": "Central Asia", "Uzbekistan": "Central Asia",
    "India": "South Asia", "Pakistan": "South Asia", "Bangladesh": "South Asia",
    "Indonesia": "Southeast Asia", "Philippines": "Southeast Asia",
    "Vietnam": "Southeast Asia", "Thailand": "Southeast Asia", "Malaysia": "Southeast Asia",
    "Singapore": "Southeast Asia",
    "China": "China",
    "Japan": "Japan Korea", "South Korea": "Japan Korea",
    "Australia": "Oceania", "New Zealand": "Oceania",
}

OWID_URL = (
    "https://raw.githubusercontent.com/owid/covid-19-data/master/public/data/"
    "owid-covid-data.csv"
)

# Simulation start date  (2020-01-01 = day 0)
SIM_START = "2020-01-01"
# Number of ticks to run (24 ticks = 360 days ≈ 2020-12-26)
N_TICKS = 360 // DAYS_PER_TICK
SEED = 7

# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def _date_to_tick(date_str: str) -> int:
    """Convert YYYY-MM-DD to simulation tick index (0-based, 15 days/tick)."""
    y, m, d = map(int, date_str.split("-"))
    y0, m0, d0 = 2020, 1, 1
    days = (y - y0) * 365 + (m - m0) * 30 + (d - d0)
    return days // DAYS_PER_TICK


def fetch_owid_cases(max_bytes: int = 60_000_000) -> dict[str, dict[int, float]]:
    """
    Download OWID CSV and return {region_key: {tick: cumulative_cases_millions}}.
    Only reads data for 2020 to keep download manageable.
    """
    print("Downloading OWID COVID data (~20-60 MB)...")
    req = urllib.request.Request(OWID_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read(max_bytes).decode("utf-8", errors="replace")

    # Parse CSV
    region_ticks: dict[str, dict[int, float]] = {r: {} for r in COUNTRY_REGION.values()}

    reader = csv.DictReader(io.StringIO(raw))
    for row in reader:
        date = row.get("date", "")
        if not date.startswith("2020"):
            continue
        country = row.get("location", "")
        region = COUNTRY_REGION.get(country)
        if region is None:
            continue
        try:
            new_cases = float(row.get("new_cases") or 0)
        except ValueError:
            new_cases = 0.0
        tick = _date_to_tick(date)
        region_ticks[region][tick] = region_ticks[region].get(tick, 0.0) + new_cases

    # Aggregate 15-day sums → millions
    result: dict[str, dict[int, float]] = {}
    for region, ticks in region_ticks.items():
        if not ticks:
            continue
        result[region] = {t: v / 1e6 for t, v in ticks.items()}
    return result


# ---------------------------------------------------------------------------
# Simulation run
# ---------------------------------------------------------------------------

def run_simulation() -> dict[str, list[float]]:
    """Run F1 scenario for N_TICKS, seeded in China. Return I(t) per region (millions)."""
    from pathlib import Path as _Path
    random.seed(SEED)
    e = SimulationEngine(disease="covid19")

    scenarios = SimulationEngine.scenarios()
    f1 = next((p for n, p in scenarios if "andemia" in n or "01" in p.stem), None)
    if f1:
        e.load_scenario(f1)
    else:
        e._initialize_seir()  # noqa: SLF001

    # Seed pandemic in China and Southeast Asia (COVID origin)
    e.trigger_event("China", "pandemic")
    e.trigger_event("Southeast Asia", "epidemic")

    sim_I: dict[str, list[float]] = {k: [] for k in e.regions}
    for _ in range(N_TICKS):
        e.step_once()
        for rk, r in e.regions.items():
            sim_I[rk].append(r.infectious_m)

    return sim_I


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def pearson_r(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 2:
        return float("nan")
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if dx == 0 or dy == 0:
        return float("nan")
    return num / (dx * dy)


def rmse(xs: list[float], ys: list[float]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(xs, ys)) / max(1, len(xs)))


def time_to_peak(series: list[float]) -> int:
    if not series:
        return -1
    return series.index(max(series))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="COVID-19 validation")
    parser.add_argument("--plot", action="store_true", help="Generate matplotlib chart")
    args = parser.parse_args()

    real_data = fetch_owid_cases()
    print("Running simulation...")
    sim_data = run_simulation()

    out_dir = Path(__file__).parent
    csv_path = out_dir / "covid_validation.csv"

    rows = []
    all_regions = sorted(set(sim_data) | set(real_data))
    for region in all_regions:
        sim_series = sim_data.get(region, [0.0] * N_TICKS)
        real_ticks = real_data.get(region, {})

        # Align real data to same tick indices as simulation (0..N_TICKS-1)
        real_series = [real_ticks.get(t, 0.0) for t in range(N_TICKS)]

        r = pearson_r(sim_series, real_series)
        err = rmse(sim_series, real_series)
        sim_peak = time_to_peak(sim_series)
        real_peak = time_to_peak(real_series) if any(real_series) else -1
        peak_diff = (sim_peak - real_peak) if real_peak >= 0 else None

        print(
            f"  {region:22s}  r={r:+.3f}  RMSE={err:.3f}M  "
            f"sim_peak=tick{sim_peak}  real_peak=tick{real_peak}"
            + (f"  diff={peak_diff:+d}" if peak_diff is not None else "")
        )
        rows.append({
            "region": region,
            "pearson_r": f"{r:.4f}" if not math.isnan(r) else "N/A",
            "rmse_millions": f"{err:.4f}",
            "sim_peak_tick": sim_peak,
            "real_peak_tick": real_peak,
            "peak_diff_ticks": peak_diff if peak_diff is not None else "N/A",
            "sim_max_I_millions": f"{max(sim_series):.3f}",
            "real_max_cases_millions": f"{max(real_series):.4f}",
        })

    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    print(f"\nSaved: {csv_path}")

    if args.plot:
        try:
            import matplotlib.pyplot as plt  # type: ignore
            fig, axes = plt.subplots(3, 5, figsize=(20, 12), sharey=False)
            axes = axes.flatten()
            ticks = list(range(N_TICKS))
            for i, region in enumerate(sorted(sim_data)):
                ax = axes[i]
                sim_s = sim_data.get(region, [0] * N_TICKS)
                real_ticks_d = real_data.get(region, {})
                real_s = [real_ticks_d.get(t, 0.0) for t in range(N_TICKS)]
                ax.plot(ticks, sim_s, label="Sim I(t)", color="#e63946")
                ax.plot(ticks, real_s, label="OWID cases", color="#4895ef", linestyle="--")
                ax.set_title(region, fontsize=8)
                ax.set_xlabel(f"tick ({DAYS_PER_TICK} dni)", fontsize=7)
                ax.set_ylabel("mln", fontsize=7)
                ax.legend(fontsize=6)
            for j in range(i + 1, len(axes)):
                axes[j].set_visible(False)
            fig.suptitle("COVID-19 2020: symulacja vs dane OWID (I(t) vs nowe przypadki)", fontsize=12)
            plt.tight_layout()
            png_path = out_dir / "covid_validation.png"
            plt.savefig(png_path, dpi=120)
            print(f"Saved: {png_path}")
        except ImportError:
            print("matplotlib nie jest zainstalowany — pomiń --plot lub: pip install matplotlib")


if __name__ == "__main__":
    main()
