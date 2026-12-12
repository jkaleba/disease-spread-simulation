"""Headless experiment runner for the Mesa-backed disease spread model."""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path
from statistics import mean
from typing import Any

from simulation.engine import SimulationEngine
from simulation.mesa_model import DiseaseSpreadMesaModel


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run disease spread scenarios without launching the Tkinter UI."
    )
    parser.set_defaults(use_real_data=True)
    parser.add_argument(
        "--scenario",
        default="all",
        help="Scenario name to run, or 'all' for every built-in scenario.",
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=24,
        help="Number of simulation ticks to run per scenario.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=7,
        help="Random seed used for reproducible runs.",
    )
    parser.add_argument(
        "--format",
        choices=("table", "json"),
        default="table",
        help="Output format printed to stdout.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional CSV file path for the aggregated scenario summary.",
    )
    parser.add_argument(
        "--real-data",
        action="store_true",
        dest="use_real_data",
        help="Use World Bank calibrated starting parameters. This is the default mode.",
    )
    parser.add_argument(
        "--base-data",
        action="store_false",
        dest="use_real_data",
        help="Force the original regions.json instead of the calibrated dataset.",
    )
    return parser.parse_args()


def _select_scenarios(requested: str) -> list[tuple[str, Path]]:
    scenarios = SimulationEngine.scenarios()
    if requested == "all":
        return scenarios

    lowered = requested.casefold()
    selected = [
        (name, path)
        for name, path in scenarios
        if lowered in name.casefold() or lowered == path.stem.casefold()
    ]
    if not selected:
        available = ", ".join(name for name, _ in scenarios)
        raise SystemExit(f"Unknown scenario '{requested}'. Available: {available}")
    return selected


def _run_scenario(
    name: str,
    path: Path,
    steps: int,
    seed: int,
    use_real_data: bool,
) -> dict[str, Any]:
    random.seed(seed)
    model = DiseaseSpreadMesaModel(use_real_data=use_real_data)
    scenario_name = model.load_scenario(path)

    initial_population = round(
        sum(region.population_m for region in model.engine.regions.values()), 2
    )
    step_rows = model.run_headless(steps)
    final_population = round(
        sum(region.population_m for region in model.engine.regions.values()), 2
    )
    flow_series = [row["flow_volume_m"] for row in step_rows]

    # --- Epidemiological summary metrics -------------------------------------
    inf_series = [row["infectious_m"] for row in step_rows]
    reff_series = [row["r_eff"] for row in step_rows]
    final = step_rows[-1] if step_rows else {}
    peak_infectious = max(inf_series) if inf_series else 0.0
    peak_tick = inf_series.index(peak_infectious) if inf_series else -1
    # Attack rate: share of the initial population that has ever been infected
    # (recovered + still infectious), a proxy for the cumulative epidemic size.
    ever_infected = final.get("recovered_m", 0.0) + final.get("infectious_m", 0.0)
    attack_rate_pct = round(min(100.0, ever_infected / initial_population * 100), 1)
    vaccinated_pct = round(final.get("vaccinated_m", 0.0) / initial_population * 100, 1)
    positive_reff = [v for v in reff_series if v > 0]
    min_r_eff = round(min(positive_reff), 3) if positive_reff else 0.0
    # First tick at/after the peak where R_eff drops below 1 (outbreak controlled).
    controlled_at_tick = next(
        (i for i, v in enumerate(reff_series) if i >= peak_tick and 0 < v < 1.0),
        None,
    )

    return {
        "scenario": scenario_name or name,
        "steps": steps,
        "seed": seed,
        "initial_population_m": initial_population,
        "final_population_m": final_population,
        "population_change_pct": round(
            ((final_population - initial_population) / initial_population) * 100, 2
        ),
        "peak_infectious_m": round(peak_infectious, 2),
        "peak_tick": peak_tick,
        "attack_rate_pct": attack_rate_pct,
        "vaccinated_pct": vaccinated_pct,
        "min_r_eff": min_r_eff,
        "controlled_at_tick": controlled_at_tick,
        "avg_flow_volume_m": round(mean(flow_series), 2) if flow_series else 0.0,
        "peak_flow_volume_m": round(max(flow_series), 2) if flow_series else 0.0,
        "active_events_final": len(model.engine.active_events),
        "final_simulation_day": model.engine.simulation_day,
    }


def _print_table(rows: list[dict[str, Any]]) -> None:
    headers = [
        "scenario",
        "population_change_pct",
        "peak_infectious_m",
        "peak_tick",
        "attack_rate_pct",
        "vaccinated_pct",
        "min_r_eff",
        "controlled_at_tick",
    ]
    widths = {
        key: max(len(key), *(len(str(row[key])) for row in rows))
        for key in headers
    }
    header_line = " | ".join(key.ljust(widths[key]) for key in headers)
    separator = "-+-".join("-" * widths[key] for key in headers)
    print(header_line)
    print(separator)
    for row in rows:
        print(" | ".join(str(row[key]).ljust(widths[key]) for key in headers))


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

    args = _parse_args()
    rows = [
        _run_scenario(name, path, args.steps, args.seed, args.use_real_data)
        for name, path in _select_scenarios(args.scenario)
    ]

    if args.format == "json":
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        _print_table(rows)

    if args.output:
        _write_csv(args.output, rows)


if __name__ == "__main__":
    main()
