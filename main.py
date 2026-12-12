"""Entry point for the Disease Spread Simulation.

Screen size is detected here — before any ui/simulation module is imported —
so that simulation.config.setup() can patch the layout constants in time for
all subsequent ``from simulation.config import X`` statements to receive the
correct screen-aware values.

Run with:
    python main.py

Or, after installing in editable mode (pip install -e .):
    disease-spread
"""

from __future__ import annotations

import argparse
import random


def _detect_screen() -> tuple[int, int]:
    """Return (screen_width, screen_height) using a throw-away Tk root."""
    import tkinter as _tk
    r = _tk.Tk()
    r.withdraw()
    sw = r.winfo_screenwidth()
    sh = r.winfo_screenheight()
    r.destroy()
    return sw, sh


def main() -> None:
    parser = argparse.ArgumentParser(description="Disease Spread Simulation")
    parser.set_defaults(use_real_data=True)
    parser.add_argument(
        "--real-data",
        action="store_true",
        dest="use_real_data",
        help=(
            "Load calibrated World Bank parameters from regions_calibrated.json. "
            "This is the default mode when the calibrated file exists."
        ),
    )
    parser.add_argument(
        "--base-data",
        action="store_false",
        dest="use_real_data",
        help="Force the original hand-authored regions.json instead of World Bank calibrated data.",
    )
    parser.add_argument(
        "--disease",
        default="covid19",
        help="Disease profile key: covid19, covid19_delta, influenza, ebola, measles (default: covid19)",
    )
    args = parser.parse_args()

    sw, sh = _detect_screen()

    # Patch layout constants BEFORE importing ui modules
    import simulation.config as _cfg
    _cfg.setup(sw, sh)

    # Now safe to import the rest
    from ui.app import App

    random.seed(7)
    app = App(use_real_data=args.use_real_data, disease=args.disease)
    app.run()


if __name__ == "__main__":
    main()
