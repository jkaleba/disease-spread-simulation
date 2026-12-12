"""Main application window — owns the event loop and user input."""

from __future__ import annotations

import math
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

from simulation.config import (
    BACKGROUND, FPS, MAP_WIDTH, PANEL_BG, SIDEBAR_WIDTH,
    WINDOW_HEIGHT, WINDOW_WIDTH,
)
from simulation.engine import SimulationEngine
from simulation.map_loader import load_world_geojson
from simulation.mesa_model import DiseaseSpreadMesaModel
from ui.detail_popup import DetailPopup
from ui.renderer import Renderer


class App:
    """Tkinter shell that wires the simulation engine to the renderer."""

    def __init__(self, use_real_data: bool = True, disease: str = "covid19") -> None:
        self.root = tk.Tk()
        self.root.title("Symulacja Rozprzestrzeniania Się Chorób")
        self.root.configure(bg=BACKGROUND)
        self.root.resizable(True, True)

        # Size the window to exactly the layout dimensions computed in main.py.
        # On most systems this fits within the usable screen area.
        self.root.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}+0+0")

        self._fullscreen: bool = False

        self.canvas = tk.Canvas(
            self.root,
            width=WINDOW_WIDTH,
            height=WINDOW_HEIGHT,
            bg=BACKGROUND,
            highlightthickness=0,
        )
        self.canvas.pack()

        self.model = DiseaseSpreadMesaModel(use_real_data=use_real_data, disease=disease)
        self.engine = self.model.engine
        self.renderer = Renderer(self.canvas)

        self.speed_multiplier: float = 1.0
        self.hover_region: str | None = None
        self.pulse_t: float = 0.0
        self.paused: bool = False
        self.heatmap_active: bool = False
        self.current_scenario: str = "Współczesna Pandemia"
        # Names of the keyboard-loadable scenarios (F1–F4), for the on-map picker
        self.scenario_names: list[str] = [n for n, _ in SimulationEngine.scenarios()[:4]]
        self._step_requested: bool = False
        self._open_popups: dict[str, DetailPopup] = {}

        self._setup_speed_slider()
        self._bind_keys()
        self._load_map()
        self._loop()

    # ------------------------------------------------------------------
    # Key / mouse bindings
    # ------------------------------------------------------------------

    def _bind_keys(self) -> None:
        r = self.root
        r.bind("<Motion>",         self._on_mouse_move)
        r.bind("<Button-1>",       self._on_left_click)
        r.bind("<Button-3>",       self._on_right_click)

        # Speed keys (root-level fine here — no text fields on map)
        r.bind("<KeyPress-plus>",  self._speed_up)
        r.bind("<KeyPress-equal>", self._speed_up)
        r.bind("<KeyPress-minus>", self._speed_down)

        # Global shortcuts — use bind_all so they fire even when
        # a child widget (slider, popup) holds keyboard focus.
        r.bind_all("<space>",      self._toggle_pause)
        r.bind_all("p",            self._toggle_pause)
        r.bind_all("P",            self._toggle_pause)
        r.bind_all("<period>",     self._step_once)   # '.' key
        r.bind_all("h",            self._toggle_heatmap)
        r.bind_all("H",            self._toggle_heatmap)
        r.bind_all("d",            self._cycle_disease)
        r.bind_all("D",            self._cycle_disease)

        # Fullscreen
        r.bind_all("<F11>",        self._toggle_fullscreen)

        # Scenarios F1–F4
        r.bind_all("<F1>",         lambda _e: self._load_scenario(0))
        r.bind_all("<F2>",         lambda _e: self._load_scenario(1))
        r.bind_all("<F3>",         lambda _e: self._load_scenario(2))
        r.bind_all("<F4>",         lambda _e: self._load_scenario(3))

        # CSV export
        r.bind_all("<Control-s>",  self._export_csv)
        r.bind_all("<Control-S>",  self._export_csv)

    # ------------------------------------------------------------------
    # Speed slider — real tk.Frame placed over the canvas sidebar area
    # ------------------------------------------------------------------

    def _setup_speed_slider(self) -> None:
        """Place a tk.Scale widget directly on the root window over the sidebar."""
        self._speed_var = tk.DoubleVar(value=self.speed_multiplier)
        self._speed_var.trace_add("write", self._on_speed_slider)

        # Outer container matches sidebar background
        frame = tk.Frame(self.root, bg=PANEL_BG, bd=0)
        frame.place(
            x=MAP_WIDTH + 18,
            y=WINDOW_HEIGHT - 46,
            width=SIDEBAR_WIDTH - 36,
            height=34,
        )

        slider = tk.Scale(
            frame,
            from_=0.5,
            to=5.0,
            resolution=0.1,
            orient=tk.HORIZONTAL,
            variable=self._speed_var,
            showvalue=False,
            bg=PANEL_BG,
            fg="#eff7ff",
            troughcolor="#0e2235",
            activebackground="#4895ef",
            highlightthickness=0,
            bd=0,
            sliderlength=22,
            cursor="hand2",
        )
        slider.pack(fill=tk.BOTH, expand=True)
        self._speed_slider_frame = frame

    # ------------------------------------------------------------------
    # Map loading
    # ------------------------------------------------------------------

    def _load_map(self) -> None:
        """Download / load cached world GeoJSON and draw static background."""
        self.canvas.create_text(
            WINDOW_WIDTH // 2, WINDOW_HEIGHT // 2,
            text="Ładowanie mapy świata…",
            fill="#4a7fa0", font=("Segoe UI", 16),
            tags="loading",
        )
        self.root.update()

        try:
            geojson = load_world_geojson()
            self.renderer.draw_background(geojson)
        except RuntimeError as exc:
            self.renderer.draw_background_error(str(exc))

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def _loop(self) -> None:
        if self.paused:
            if self._step_requested:
                self.model.step_once()
                self._step_requested = False
        else:
            self.model.advance(1 / FPS, self.speed_multiplier)

        self.pulse_t += 2 * math.pi / (FPS * 3)   # full cycle every 3 s

        self.renderer.draw_frame(
            regions=self.engine.regions,
            flows=self.engine.flows,
            dot_cache=self.engine.dot_cache,
            active_events=self.engine.active_events,
            simulation_day=self.engine.simulation_day,
            speed_multiplier=self.speed_multiplier,
            hover_region=self.hover_region,
            pulse_t=self.pulse_t,
            heatmap_active=self.heatmap_active,
            paused=self.paused,
            scenario_name=self.current_scenario,
            scenario_names=self.scenario_names,
            world_pop_series=self.engine.history.world_population_series(),
            flow_vol_series=self.engine.history.flow_volume_series(),
            seir_I_series=self.engine.history.seir_infectious_series(),
            reff=self.engine.history.current_reff(),
            disease_name=self.engine.disease.get("display_name", ""),
        )
        self.root.after(1000 // FPS, self._loop)

    # ------------------------------------------------------------------
    # Region hit-test
    # ------------------------------------------------------------------

    def _find_region(self, x: float, y: float) -> str | None:
        """Return the key of the region nearest to (x, y), or None."""
        if x > MAP_WIDTH:
            return None
        return next(
            (
                key
                for key, region in self.engine.regions.items()
                if math.hypot(x - region.x, y - region.y) <= 46
            ),
            None,
        )

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_mouse_move(self, event: tk.Event) -> None:  # type: ignore[type-arg]
        self.hover_region = self._find_region(event.x, event.y)

    def _on_left_click(self, event: tk.Event) -> None:  # type: ignore[type-arg]
        key = self._find_region(event.x, event.y)
        if key:
            self._open_detail(key)

    def _on_right_click(self, event: tk.Event) -> None:  # type: ignore[type-arg]
        key = self._find_region(event.x, event.y)
        if key is None:
            return

        region = self.engine.regions[key]
        menu = tk.Menu(self.root, tearoff=False,
                       bg="#0b1925", fg="#eff7ff",
                       activebackground="#1e3650", activeforeground="#eff7ff",
                       relief=tk.FLAT, bd=0)

        menu.add_command(label=f"  {region.name}  ", state=tk.DISABLED)
        menu.add_separator()
        menu.add_command(label="Szczegóły regionu",
                         command=lambda: self._open_detail(key))
        menu.add_separator()

        # Event sub-menu
        from simulation.events import EVENT_TYPES  # local to keep startup fast
        events_menu = tk.Menu(menu, tearoff=False,
                              bg="#0b1925", fg="#eff7ff",
                              activebackground="#1e3650", activeforeground="#eff7ff",
                              relief=tk.FLAT)
        for et in EVENT_TYPES:
            events_menu.add_command(
                label=et.name,
                command=lambda k=key, ek=et.key: self.engine.trigger_event(k, ek),
            )
        menu.add_cascade(label="Wyzwól zdarzenie", menu=events_menu)
        menu.add_separator()
        menu.add_command(label="Eksportuj CSV  (Ctrl+S)", command=self._export_csv)

        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # ------------------------------------------------------------------
    # Playback controls
    # ------------------------------------------------------------------

    def _toggle_pause(self, _: tk.Event | None = None) -> None:  # type: ignore[type-arg]
        self.paused = not self.paused

    def _step_once(self, _: tk.Event | None = None) -> None:  # type: ignore[type-arg]
        """Advance one tick (works whether paused or not)."""
        if self.paused:
            self._step_requested = True
        else:
            # Pause first so the user can keep stepping
            self.paused = True
            self._step_requested = True

    def _speed_up(self, _: tk.Event) -> None:  # type: ignore[type-arg]
        self.speed_multiplier = min(5.0, round(self.speed_multiplier + 0.5, 1))
        self._speed_var.set(self.speed_multiplier)

    def _speed_down(self, _: tk.Event) -> None:  # type: ignore[type-arg]
        self.speed_multiplier = max(0.5, round(self.speed_multiplier - 0.5, 1))
        self._speed_var.set(self.speed_multiplier)

    def _on_speed_slider(self, *_: object) -> None:
        """Called whenever the ttk.Scale variable changes."""
        self.speed_multiplier = round(self._speed_var.get(), 2)

    def _toggle_heatmap(self, _: tk.Event | None = None) -> None:  # type: ignore[type-arg]
        self.heatmap_active = not self.heatmap_active

    def _cycle_disease(self, _: tk.Event | None = None) -> None:  # type: ignore[type-arg]
        from simulation.diseases import disease_keys
        keys = disease_keys()
        current = self.engine.disease_key
        idx = keys.index(current) if current in keys else 0
        next_key = keys[(idx + 1) % len(keys)]
        self.engine.set_disease(next_key)
        self.engine._initialize_seir()  # noqa: SLF001

    def _toggle_fullscreen(self, _: tk.Event | None = None) -> None:  # type: ignore[type-arg]
        self._fullscreen = not self._fullscreen
        self.root.attributes("-fullscreen", self._fullscreen)
        if not self._fullscreen:
            # Restore explicit geometry after leaving fullscreen
            self.root.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}+0+0")

    # ------------------------------------------------------------------
    # Scenarios
    # ------------------------------------------------------------------

    def _load_scenario(self, index: int) -> None:
        """Load scenario by 0-based index (matching F1–F4)."""
        scenarios = SimulationEngine.scenarios()
        if index >= len(scenarios):
            return
        name, path = scenarios[index]
        self.current_scenario = self.model.load_scenario(path)
        # Close any open detail popups — region state was reset
        for popup in list(self._open_popups.values()):
            popup._close()  # noqa: SLF001

    # ------------------------------------------------------------------
    # Detail popup
    # ------------------------------------------------------------------

    def _open_detail(self, region_key: str) -> None:
        """Open (or raise) the detail window for *region_key*."""
        if region_key in self._open_popups:
            try:
                self._open_popups[region_key].lift()
                return
            except tk.TclError:
                del self._open_popups[region_key]

        popup = DetailPopup(
            self.root,
            region_key=region_key,
            engine=self.engine,
            on_close=self._close_popup,
        )
        self._open_popups[region_key] = popup

    def _close_popup(self, region_key: str) -> None:
        self._open_popups.pop(region_key, None)

    # ------------------------------------------------------------------
    # CSV export
    # ------------------------------------------------------------------

    def _export_csv(self, _: tk.Event | None = None) -> None:  # type: ignore[type-arg]
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            initialfile="infection_history.csv",
            title="Eksportuj historię symulacji",
        )
        if not path:
            return
        try:
            self.engine.history.export_csv(Path(path), self.engine.regions)
            messagebox.showinfo("Eksport", f"Dane zapisano:\n{path}")
        except OSError as exc:
            messagebox.showerror("Błąd eksportu", str(exc))

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    def run(self) -> None:
        self.root.mainloop()
