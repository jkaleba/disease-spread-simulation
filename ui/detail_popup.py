"""Detail popup window for a single region.

Shows:
  • Live parameter sliders (economy, climate, stability, border_openness)
  • Sparkline of population over time
  • List of currently active events
Auto-refreshes every 500 ms.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING

from simulation.config import (
    BACKGROUND,
    OCEAN_BOTTOM,
    PANEL_BG,
    PANEL_LINE,
    TEXT_MUTED,
    TEXT_PRIMARY,
)
from simulation.events import EVENT_TYPES

if TYPE_CHECKING:
    from simulation.engine import SimulationEngine

_ACCENT = "#4895ef"
_GREEN  = "#52b788"
_RED    = "#e63946"
_GOLD   = "#ffd166"

_SLIDER_PARAMS: list[tuple[str, str]] = [
    ("economy",         "Służba zdrowia"),
    ("climate",         "Sanitacja"),
    ("stability",       "Zarządzanie kryzysowe"),
    ("border_openness", "Poziom izolacji"),
    ("gini",            "Nierówności (Gini)"),
]


class DetailPopup(tk.Toplevel):
    """Floating window with region details and editable parameters."""

    def __init__(self, parent: tk.Misc, region_key: str, engine: SimulationEngine,
                 on_close: object = None) -> None:
        super().__init__(parent)
        self._rk = region_key
        self._engine = engine
        self._on_close = on_close
        self._alive = True

        region = engine.regions[region_key]
        self.title(f"Region: {region.name}")
        self.geometry("420x560")
        self.configure(bg=PANEL_BG)
        self.resizable(False, False)

        # Keep on top of the main window, but don't block it
        self.transient(parent)

        self.protocol("WM_DELETE_WINDOW", self._close)

        self._build_ui()
        self._refresh()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        pad = dict(padx=12, pady=4)

        # --- Title bar ---
        top = tk.Frame(self, bg=PANEL_BG)
        top.pack(fill=tk.X, padx=12, pady=(10, 4))
        self._lbl_name = tk.Label(top, text="", font=("Segoe UI", 14, "bold"),
                                  bg=PANEL_BG, fg=TEXT_PRIMARY)
        self._lbl_name.pack(side=tk.LEFT)
        self._lbl_pop = tk.Label(top, text="", font=("Segoe UI", 10),
                                 bg=PANEL_BG, fg=TEXT_MUTED)
        self._lbl_pop.pack(side=tk.RIGHT, padx=4)

        _sep(self)

        # --- Parameter sliders ---
        slider_frame = tk.Frame(self, bg=PANEL_BG)
        slider_frame.pack(fill=tk.X, **pad)

        self._slider_vars: dict[str, tk.DoubleVar] = {}
        self._slider_labels: dict[str, tk.Label] = {}

        for attr, label in _SLIDER_PARAMS:
            row = tk.Frame(slider_frame, bg=PANEL_BG)
            row.pack(fill=tk.X, pady=3)

            tk.Label(row, text=label, width=18, anchor="w",
                     bg=PANEL_BG, fg=TEXT_MUTED,
                     font=("Segoe UI", 9)).pack(side=tk.LEFT)

            var = tk.DoubleVar(value=0.5)
            self._slider_vars[attr] = var
            lo, hi = (0.0, 1.0) if attr == "gini" else (0.05, 1.0)
            s = ttk.Scale(row, from_=lo, to=hi, orient=tk.HORIZONTAL,
                          variable=var, length=180,
                          command=lambda v, a=attr: self._on_slider(a, float(v)))
            s.pack(side=tk.LEFT, padx=(0, 6))

            lbl = tk.Label(row, text="0.50", width=5, anchor="w",
                           bg=PANEL_BG, fg=_ACCENT,
                           font=("Segoe UI", 9, "bold"))
            lbl.pack(side=tk.LEFT)
            self._slider_labels[attr] = lbl

        _sep(self)

        # --- Event trigger buttons ---
        ev_frame = tk.Frame(self, bg=PANEL_BG)
        ev_frame.pack(fill=tk.X, padx=12, pady=2)
        tk.Label(ev_frame, text="Wyzwól zdarzenie:", bg=PANEL_BG, fg=TEXT_MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 4))

        btn_row1 = tk.Frame(ev_frame, bg=PANEL_BG)
        btn_row1.pack(fill=tk.X)
        btn_row2 = tk.Frame(ev_frame, bg=PANEL_BG)
        btn_row2.pack(fill=tk.X, pady=(3, 0))

        event_colors = {
            "war": _RED, "crisis": _GOLD, "disaster": "#e07a3c",
            "epidemic": "#c77dff", "boom": _GREEN, "stabilization": _ACCENT,
            "drought": "#e0a03c", "revolution": _RED,
        }
        for i, et in enumerate(EVENT_TYPES):
            color = event_colors.get(et.key, TEXT_MUTED)
            row = btn_row1 if i < 4 else btn_row2
            tk.Button(
                row, text=et.name[:12], width=10,
                bg="#152636", fg=color, relief=tk.FLAT,
                activebackground="#1e3650", activeforeground=color,
                font=("Segoe UI", 8),
                command=lambda k=et.key: self._trigger_event(k),
            ).pack(side=tk.LEFT, padx=2)

        _sep(self)

        # --- Sparkline canvas ---
        tk.Label(self, text="Populacja (historia)", bg=PANEL_BG, fg=TEXT_MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=12)
        self._spark = tk.Canvas(self, width=396, height=80,
                                bg=OCEAN_BOTTOM, highlightthickness=0)
        self._spark.pack(padx=12, pady=(2, 4))

        _sep(self)

        # --- Active events list ---
        tk.Label(self, text="Aktywne zdarzenia:", bg=PANEL_BG, fg=TEXT_MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w", padx=12)
        self._events_frame = tk.Frame(self, bg=PANEL_BG)
        self._events_frame.pack(fill=tk.X, padx=12, pady=(2, 8))

    # ------------------------------------------------------------------
    # Refresh (called every 500 ms)
    # ------------------------------------------------------------------

    def _refresh(self) -> None:
        if not self._alive:
            return

        region = self._engine.regions.get(self._rk)
        if region is None:
            return

        # Header
        self._lbl_name.config(text=region.name)
        self._lbl_pop.config(text=f"{region.population_m:.1f} M  |  "
                                   f"Podatni {region.youth_ratio*100:.0f}%")

        # Sliders
        for attr, _ in _SLIDER_PARAMS:
            val = getattr(region, attr, 0.5)
            self._slider_vars[attr].set(val)
            self._slider_labels[attr].config(text=f"{val:.2f}")

        # Sparkline
        self._draw_sparkline()

        # Active events
        for w in self._events_frame.winfo_children():
            w.destroy()
        active_here = [ev for ev in self._engine.active_events
                       if ev.region_key == self._rk]
        if active_here:
            for ev in active_here:
                remaining = ev.end_day - self._engine.simulation_day
                color = ev.event_type.color
                txt = f"• {ev.event_type.name}  ({remaining} dni)"
                tk.Label(self._events_frame, text=txt, bg=PANEL_BG, fg=color,
                         font=("Segoe UI", 9), anchor="w").pack(anchor="w")
        else:
            tk.Label(self._events_frame, text="Brak aktywnych zdarzeń",
                     bg=PANEL_BG, fg=TEXT_MUTED,
                     font=("Segoe UI", 9, "italic")).pack(anchor="w")

        self.after(500, self._refresh)

    # ------------------------------------------------------------------
    # Sparkline drawing
    # ------------------------------------------------------------------

    def _draw_sparkline(self) -> None:
        c = self._spark
        c.delete("all")
        w, h = 396, 80

        series = self._engine.history.population_series(self._rk)
        if len(series) < 2:
            c.create_text(w // 2, h // 2, text="Za mało danych",
                          fill=TEXT_MUTED, font=("Segoe UI", 9))
            return

        pops = [p for _, p in series]
        lo, hi = min(pops), max(pops)
        if hi == lo:
            hi = lo + 0.1

        margin_x, margin_y = 6, 8
        cw = w - margin_x * 2
        ch = h - margin_y * 2
        n = len(series)

        def _sx(i: int) -> float:
            return margin_x + i / (n - 1) * cw

        def _sy(val: float) -> float:
            return margin_y + ch - (val - lo) / (hi - lo) * ch

        # Fill area
        fill_pts: list[float] = [margin_x, h - margin_y]
        for i, (_, p) in enumerate(series):
            fill_pts.extend((_sx(i), _sy(p)))
        fill_pts.extend([w - margin_x, h - margin_y])
        c.create_polygon(fill_pts, fill="#1a3a5c", outline="")

        # Line
        line_pts: list[float] = []
        for i, (_, p) in enumerate(series):
            line_pts.extend((_sx(i), _sy(p)))
        c.create_line(line_pts, fill=_ACCENT, width=2, smooth=True)

        # Last value label
        last_pop = pops[-1]
        c.create_text(w - 4, margin_y, anchor="ne",
                      text=f"{last_pop:.1f} M",
                      fill=TEXT_PRIMARY, font=("Segoe UI", 8, "bold"))
        # Range labels
        c.create_text(margin_x, h - 2, anchor="sw",
                      text=f"{lo:.1f}", fill=TEXT_MUTED, font=("Segoe UI", 7))
        c.create_text(margin_x, margin_y, anchor="nw",
                      text=f"{hi:.1f}", fill=TEXT_MUTED, font=("Segoe UI", 7))

    # ------------------------------------------------------------------
    # Handlers
    # ------------------------------------------------------------------

    def _on_slider(self, attr: str, val: float) -> None:
        region = self._engine.regions.get(self._rk)
        if region is not None:
            setattr(region, attr, round(val, 3))
            self._slider_labels[attr].config(text=f"{val:.2f}")

    def _trigger_event(self, event_key: str) -> None:
        self._engine.trigger_event(self._rk, event_key)

    def _close(self) -> None:
        self._alive = False
        if callable(self._on_close):
            self._on_close(self._rk)
        self.destroy()


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _sep(parent: tk.Widget) -> None:
    tk.Frame(parent, height=1, bg=PANEL_LINE).pack(fill=tk.X, padx=12, pady=4)
