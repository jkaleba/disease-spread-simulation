"""Renderer — translates simulation state into tkinter canvas calls.

Two-pass strategy:
  • Background (draw_background): ocean, graticule, country polygons — drawn once.
  • Frame     (draw_frame):        everything animated — tagged "anim", replaced each tick.
"""

from __future__ import annotations

import math
import tkinter as tk
from typing import TYPE_CHECKING

from simulation.config import (
    GRATICULE,
    LAND_FILL,
    LAND_OUTLINE,
    MAP_LAT_MAX,
    MAP_LAT_MIN,
    MAP_WIDTH,
    OCEAN_BOTTOM,
    OCEAN_TOP,
    PANEL_BG,
    PANEL_LINE,
    SIDEBAR_WIDTH,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WINDOW_HEIGHT,
    WINDOW_WIDTH,
)
from simulation.models import TRANSMISSION_COLORS

if TYPE_CHECKING:
    from simulation.engine import DotCache
    from simulation.events import ActiveEvent
    from simulation.models import InfectionFlow, Region

# ---------------------------------------------------------------------------
# Map projection
# ---------------------------------------------------------------------------
_LAT_SPAN = MAP_LAT_MAX - MAP_LAT_MIN


def _px(lon: float, lat: float) -> tuple[float, float]:
    x = (lon + 180.0) / 360.0 * MAP_WIDTH
    y = (MAP_LAT_MAX - lat) / _LAT_SPAN * WINDOW_HEIGHT
    return x, y


def _arc_ctrl(x0: float, y0: float, x1: float, y1: float) -> tuple[float, float]:
    dist = math.hypot(x1 - x0, y1 - y0)
    return (x0 + x1) / 2, (y0 + y1) / 2 - dist * 0.28


def _bezier(t: float, x0: float, y0: float, cx: float, cy: float,
            x1: float, y1: float) -> tuple[float, float]:
    mt = 1 - t
    return (mt * mt * x0 + 2 * mt * t * cx + t * t * x1,
            mt * mt * y0 + 2 * mt * t * cy + t * t * y1)


def _bezier_pts(x0: float, y0: float, cx: float, cy: float,
                x1: float, y1: float, steps: int = 24) -> list[float]:
    pts: list[float] = []
    for i in range(steps + 1):
        bx, by = _bezier(i / steps, x0, y0, cx, cy, x1, y1)
        pts.extend((bx, by))
    return pts


# ---------------------------------------------------------------------------
# GeoJSON pre-processing
# ---------------------------------------------------------------------------

def _prepare_country_polys(geojson: dict) -> list[list[float]]:
    result: list[list[float]] = []
    for feature in geojson.get("features", []):
        geom = feature.get("geometry") or {}
        coords = geom.get("coordinates", [])
        gtype = geom.get("type", "")
        rings: list[list] = []
        if gtype == "Polygon":
            rings = coords[:1]
        elif gtype == "MultiPolygon":
            for poly in coords:
                rings.extend(poly[:1])
        for ring in rings:
            flat: list[float] = []
            for lon, lat in ring:
                x, y = _px(lon, lat)
                flat.extend((x, y))
            if len(flat) >= 6:
                result.append(flat)
    return result


# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------

def _blend(ca: str, cb: str, t: float) -> str:
    def p(c: str) -> tuple[int, int, int]:
        return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
    a, b = p(ca), p(cb)
    r, g, bv = (int(a[i] + (b[i] - a[i]) * t) for i in range(3))
    return f"#{r:02x}{g:02x}{bv:02x}"


def _brighten(color: str, f: float) -> str:
    ch = [int(color[i: i + 2], 16) for i in (1, 3, 5)]
    bv = [min(255, int(c + (255 - c) * f)) for c in ch]
    return f"#{bv[0]:02x}{bv[1]:02x}{bv[2]:02x}"


def _darken(color: str, f: float) -> str:
    ch = [int(color[i: i + 2], 16) for i in (1, 3, 5)]
    bv = [max(0, int(c * (1 - f))) for c in ch]
    return f"#{bv[0]:02x}{bv[1]:02x}{bv[2]:02x}"


def _heat_color(t: float) -> str:
    """Blue → teal → orange → dark-red heat ramp."""
    t = max(0.0, min(1.0, t))
    if t < 0.33:
        return _blend("#0a1628", "#1a5c46", t / 0.33)
    elif t < 0.66:
        return _blend("#1a5c46", "#b87818", (t - 0.33) / 0.33)
    else:
        return _blend("#b87818", "#7a1010", (t - 0.66) / 0.34)


# ---------------------------------------------------------------------------
# Glow helper
# ---------------------------------------------------------------------------

def _glow(c: tk.Canvas, x: float, y: float, r: float, color: str,
          bg: str, layers: int = 4, spread: int = 4,
          tags: str | tuple = "anim") -> None:
    for i in range(layers, 0, -1):
        ratio = i / layers
        gr = r + (layers - i + 1) * spread
        gc = _blend(bg, color, ratio * 0.55)
        c.create_oval(x - gr, y - gr, x + gr, y + gr,
                      fill=gc, outline="", tags=tags)
    c.create_oval(x - r, y - r, x + r, y + r, fill=color, outline="", tags=tags)


# ---------------------------------------------------------------------------
# Renderer
# ---------------------------------------------------------------------------

class Renderer:
    def __init__(self, canvas: tk.Canvas) -> None:
        self._c = canvas
        self._country_polys: list[list[float]] = []

    # ------------------------------------------------------------------
    # One-time background
    # ------------------------------------------------------------------

    def draw_background(self, geojson: dict) -> None:
        self._c.delete("all")
        self._draw_ocean()
        self._draw_graticule()
        self._country_polys = _prepare_country_polys(geojson)
        for poly in self._country_polys:
            self._c.create_polygon(
                poly, fill=LAND_FILL, outline=LAND_OUTLINE, width=1, tags="bg",
            )
        self._c.create_rectangle(
            MAP_WIDTH, 0, WINDOW_WIDTH, WINDOW_HEIGHT,
            fill=PANEL_BG, outline=PANEL_BG, tags="bg",
        )
        self._c.create_line(
            MAP_WIDTH, 0, MAP_WIDTH, WINDOW_HEIGHT,
            fill=PANEL_LINE, width=1, tags="bg",
        )

    def draw_background_error(self, message: str) -> None:
        self._c.delete("all")
        self._draw_ocean()
        self._draw_graticule()
        self._c.create_rectangle(
            MAP_WIDTH, 0, WINDOW_WIDTH, WINDOW_HEIGHT,
            fill=PANEL_BG, outline=PANEL_BG,
        )
        self._c.create_text(
            MAP_WIDTH // 2, WINDOW_HEIGHT // 2,
            text=f"Błąd ładowania mapy:\n{message}",
            fill="#ff6b6b", font=("Segoe UI", 11),
            justify="center", width=MAP_WIDTH - 60,
        )

    def _draw_ocean(self) -> None:
        steps = 32
        for i in range(steps):
            color = _blend(OCEAN_TOP, OCEAN_BOTTOM, i / max(1, steps - 1))
            top = int(i * WINDOW_HEIGHT / steps)
            bot = int((i + 1) * WINDOW_HEIGHT / steps)
            self._c.create_rectangle(0, top, MAP_WIDTH, bot,
                                     fill=color, outline=color, tags="bg")

    def _draw_graticule(self) -> None:
        for lat in range(-60, 90, 30):
            _, y = _px(0, lat)
            if 0 <= y <= WINDOW_HEIGHT:
                self._c.create_line(0, y, MAP_WIDTH, y,
                                    fill=GRATICULE, width=1, dash=(3, 6), tags="bg")
                label = "Rów." if lat == 0 else f"{abs(lat)}°{'N' if lat > 0 else 'S'}"
                self._c.create_text(6, y - 7, anchor="w", text=label,
                                    fill=GRATICULE, font=("Consolas", 7), tags="bg")
        for lon in range(-150, 181, 30):
            x, _ = _px(lon, 0)
            if 0 <= x <= MAP_WIDTH:
                self._c.create_line(x, 0, x, WINDOW_HEIGHT,
                                    fill=GRATICULE, width=1, dash=(3, 6), tags="bg")
                label = f"{abs(lon)}°{'E' if lon > 0 else ('W' if lon < 0 else '')}"
                self._c.create_text(x + 3, WINDOW_HEIGHT - 10, anchor="w",
                                    text=label, fill=GRATICULE,
                                    font=("Consolas", 7), tags="bg")

    # ------------------------------------------------------------------
    # Per-frame animated layer
    # ------------------------------------------------------------------

    def draw_frame(
        self,
        *,
        regions: dict[str, Region],
        flows: list[InfectionFlow],
        dot_cache: DotCache,
        active_events: list[ActiveEvent],
        simulation_day: int,
        speed_multiplier: float,
        hover_region: str | None,
        pulse_t: float,
        heatmap_active: bool = False,
        paused: bool = False,
        scenario_name: str = "",
        scenario_names: list[str] | None = None,
        world_pop_series: list[tuple[int, float]] | None = None,
        flow_vol_series: list[tuple[int, float]] | None = None,
        seir_I_series: list[tuple[int, float]] | None = None,
        reff: float = 0.0,
        disease_name: str = "",
    ) -> None:
        self._c.delete("anim")
        if heatmap_active:
            self._draw_heatmap(regions)
        self._draw_route_arcs(regions)
        self._draw_flow_arcs(regions, flows)
        self._draw_region_markers(regions, dot_cache, active_events, pulse_t)
        self._draw_scenario_panel(scenario_names, scenario_name)
        self._draw_sidebar(
            regions, active_events, simulation_day, speed_multiplier,
            paused=paused, scenario_name=scenario_name,
            reff=reff, disease_name=disease_name,
        )
        self._draw_global_charts(world_pop_series, seir_I_series or flow_vol_series)
        if hover_region:
            self._draw_tooltip(regions, active_events, hover_region)

    # ------------------------------------------------------------------
    # Heatmap overlay
    # ------------------------------------------------------------------

    def _draw_heatmap(self, regions: dict[str, Region]) -> None:
        max_pop = max(r.population_m for r in regions.values())
        for region in sorted(regions.values(), key=lambda r: r.population_m):
            ratio = region.population_m / max_pop
            r_base = 55 + ratio * 145
            for layer in range(8, 0, -1):
                t = ratio * layer / 8
                lr = r_base * layer / 8
                color = _heat_color(t)
                self._c.create_oval(
                    region.x - lr, region.y - lr * 0.6,
                    region.x + lr, region.y + lr * 0.6,
                    fill=color, outline="", tags="anim",
                )

    # ------------------------------------------------------------------
    # Route arcs (potential corridors)
    # ------------------------------------------------------------------

    def _draw_route_arcs(self, regions: dict[str, Region]) -> None:
        drawn: set[tuple[str, str]] = set()
        for key, region in regions.items():
            for nbr_key in region.neighbors:
                pair = (min(key, nbr_key), max(key, nbr_key))
                if pair in drawn:
                    continue
                drawn.add(pair)
                nbr = regions[nbr_key]
                cx, cy = _arc_ctrl(region.x, region.y, nbr.x, nbr.y)
                pts = _bezier_pts(region.x, region.y, cx, cy, nbr.x, nbr.y)
                self._c.create_line(pts, fill="#2a4f6e", width=1,
                                    dash=(4, 8), tags="anim")

    # ------------------------------------------------------------------
    # Flow arcs — thick + colored by migrant class
    # ------------------------------------------------------------------

    def _draw_flow_arcs(
        self, regions: dict[str, Region], flows: list[InfectionFlow]
    ) -> None:
        for flow in flows:
            src, tgt = regions[flow.source], regions[flow.target]
            cx, cy = _arc_ctrl(src.x, src.y, tgt.x, tgt.y)
            color = TRANSMISSION_COLORS.get(flow.transmission_type, "#4895ef")

            # Faded full-arc trail showing the whole path
            pts = _bezier_pts(src.x, src.y, cx, cy, tgt.x, tgt.y)
            width = max(1, min(7, flow.people_m * 0.65))
            arc_color = _blend(OCEAN_BOTTOM, color, 0.35)
            self._c.create_line(pts, fill=arc_color, width=width,
                                capstyle=tk.ROUND, tags="anim")

            # Glowing dot at current position
            px, py = _bezier(flow.progress, src.x, src.y, cx, cy, tgt.x, tgt.y)
            r = 3.5 + min(7, flow.people_m * 0.7)
            _glow(self._c, px, py, r, color, OCEAN_BOTTOM, layers=3, spread=3)

    # ------------------------------------------------------------------
    # Region markers
    # ------------------------------------------------------------------

    def _draw_region_markers(
        self,
        regions: dict[str, Region],
        dot_cache: DotCache,
        active_events: list[ActiveEvent],
        pulse_t: float,
    ) -> None:
        pulse = 0.5 + 0.5 * math.sin(pulse_t)

        for key, region in regions.items():
            region_events = [ev for ev in active_events if ev.region_key == key]

            # Population dot cloud
            for dx, dy, color in dot_cache[key]:
                self._c.create_oval(
                    dx - 2.2, dy - 2.2, dx + 2.2, dy + 2.2,
                    fill=color, outline="", tags="anim",
                )

            # Pulsing outer ring — red for bad events or high infectious fraction
            base_r = 18 + min(32, math.sqrt(max(1.0, region.population_m)) * 0.44)
            ring_r = base_r + pulse * 6
            has_bad = any(
                ev.event_type.stability_delta < -0.1 or ev.event_type.economy_delta < -0.1
                for ev in region_events
            )
            i_frac = region.infectious_fraction
            if i_frac > 0.02 or has_bad:
                tint = min(1.0, i_frac * 20)   # 0 at i_frac=0, 1 at i_frac≥5%
                ring_col = _blend(region.color, "#e63946", max(0.3, tint))
            else:
                ring_col = _brighten(region.color, 0.25)
            self._c.create_oval(
                region.x - ring_r, region.y - ring_r,
                region.x + ring_r, region.y + ring_r,
                outline=ring_col, width=2, tags="anim",
            )

            # Inner static ring
            self._c.create_oval(
                region.x - base_r + 5, region.y - base_r + 5,
                region.x + base_r - 5, region.y + base_r - 5,
                outline=_darken(region.color, 0.15), width=1, tags="anim",
            )

            # Central glow dot
            _glow(self._c, region.x, region.y, 4,
                  TEXT_PRIMARY, OCEAN_BOTTOM, layers=3, spread=3)

            # Name label with shadow
            lx, ly = region.x, region.y - ring_r - 14
            self._c.create_text(lx + 1, ly + 1, text=region.name,
                                fill="#020a10", font=("Segoe UI Semibold", 10), tags="anim")
            self._c.create_text(lx, ly, text=region.name,
                                fill=TEXT_PRIMARY, font=("Segoe UI Semibold", 10), tags="anim")

            # Population label
            self._c.create_text(
                region.x, region.y + ring_r + 12,
                text=f"{region.population_m:.0f} mln",
                fill=TEXT_MUTED, font=("Segoe UI", 9), tags="anim",
            )

            # Event badges
            badge_y = region.y + ring_r + 26
            for ev in region_events:
                tag = ev.event_type.tag
                bw = max(40, len(tag) * 6 + 10)
                bx = region.x - bw // 2
                self._c.create_rectangle(
                    bx, badge_y - 6, bx + bw, badge_y + 7,
                    fill=_darken(ev.event_type.color, 0.45),
                    outline=ev.event_type.color,
                    width=1, tags="anim",
                )
                self._c.create_text(
                    region.x, badge_y,
                    text=tag, fill=ev.event_type.color,
                    font=("Consolas", 7), tags="anim",
                )
                badge_y += 16

    # ------------------------------------------------------------------
    # Sidebar
    # ------------------------------------------------------------------

    def _draw_scenario_panel(
        self, scenario_names: list[str] | None, current: str
    ) -> None:
        """Bottom-left overlay listing the F1–F4 scenarios, highlighting the
        one currently running so the user can see what is active and what else
        is available to load."""
        if not scenario_names:
            return
        names = scenario_names[:4]
        x0 = 16
        w = 252
        row_h = 18
        header_h = 24
        h = header_h + row_h * len(names) + 8
        y1 = WINDOW_HEIGHT - 16
        y0 = y1 - h

        self._c.create_rectangle(
            x0, y0, x0 + w, y1,
            fill=PANEL_BG, outline=PANEL_LINE, width=1, tags="anim",
        )
        self._c.create_text(
            x0 + 12, y0 + 14, anchor="w", text="SCENARIUSZE",
            fill=TEXT_MUTED, font=("Segoe UI", 8), tags="anim",
        )
        self._c.create_text(
            x0 + w - 12, y0 + 14, anchor="e", text="F1–F4   ·   d: choroba",
            fill=_blend(PANEL_BG, TEXT_MUTED, 0.6), font=("Consolas", 7), tags="anim",
        )

        ry = y0 + header_h + 6
        for i, name in enumerate(names):
            cy = ry + i * row_h
            active = name == current
            if active:
                self._c.create_rectangle(
                    x0 + 4, cy - 8, x0 + w - 4, cy + 9,
                    fill=_blend(PANEL_BG, "#ffd166", 0.22), outline="", tags="anim",
                )
            key_col = "#ffd166" if active else TEXT_MUTED
            name_col = TEXT_PRIMARY if active else _blend(PANEL_BG, TEXT_PRIMARY, 0.65)
            weight = "bold" if active else "normal"
            marker = "▶" if active else "  "
            self._c.create_text(
                x0 + 12, cy, anchor="w", text=f"{marker} F{i + 1}",
                fill=key_col, font=("Consolas", 9, weight), tags="anim",
            )
            self._c.create_text(
                x0 + 60, cy, anchor="w", text=name,
                fill=name_col, font=("Segoe UI", 9, weight), tags="anim",
            )

    def _draw_sidebar(
        self,
        regions: dict[str, Region],
        active_events: list[ActiveEvent],
        simulation_day: int,
        speed: float,
        *,
        paused: bool = False,
        scenario_name: str = "",
        reff: float = 0.0,
        disease_name: str = "",
    ) -> None:
        x0 = MAP_WIDTH + 24
        right = WINDOW_WIDTH - 18
        bar_w = SIDEBAR_WIDTH - 55

        # Title
        self._c.create_text(x0, 28, anchor="w", text="Symulacja Chorób",
                            fill=TEXT_PRIMARY, font=("Segoe UI Semibold", 17), tags="anim")
        self._c.create_text(x0, 46, anchor="w",
                            text=scenario_name or "Globalne Ogniska Zakażeń",
                            fill=TEXT_MUTED, font=("Segoe UI", 9), tags="anim")

        self._c.create_line(x0, 59, right, 59, fill=PANEL_LINE, width=1, tags="anim")

        # Day + speed + pause
        self._c.create_text(x0, 75, anchor="w", text="Dzień symulacji",
                            fill=TEXT_MUTED, font=("Segoe UI", 9), tags="anim")
        self._c.create_text(right, 75, anchor="e", text=f"{simulation_day:,}",
                            fill=TEXT_PRIMARY, font=("Segoe UI Semibold", 12), tags="anim")

        pause_str = "  [PAUZA]" if paused else ""
        speed_col = "#e63946" if paused else TEXT_MUTED
        self._c.create_text(x0, 93, anchor="w",
                            text=f"Prędkość x{speed:.1f}{pause_str}",
                            fill=speed_col, font=("Consolas", 9), tags="anim")

        # R_eff + disease name
        if reff > 0:
            reff_col = "#e63946" if reff > 1.5 else "#f4a261" if reff > 1.0 else "#52b788"
            reff_arrow = "▲ rośnie" if reff > 1.0 else "▼ maleje"
            self._c.create_text(x0, 107, anchor="w",
                                text=f"Rₑₑₑ = {reff:.2f}  {reff_arrow}",
                                fill=reff_col, font=("Consolas", 8, "bold"), tags="anim")
        if disease_name:
            self._c.create_text(right, 107, anchor="e",
                                text=disease_name,
                                fill=TEXT_MUTED, font=("Consolas", 7), tags="anim")

        self._c.create_text(x0, 118, anchor="w",
                            text="p pauza  . krok  +/−  h heatmapa  F1-F4 scen.  d choroba  klik→szczeg.",
                            fill=_blend(PANEL_BG, TEXT_MUTED, 0.6),
                            font=("Consolas", 7), tags="anim")

        self._c.create_line(x0, 129, right, 129, fill=PANEL_LINE, width=1, tags="anim")
        self._c.create_text(x0, 143, anchor="w", text="REGIONY",
                            fill=TEXT_MUTED, font=("Segoe UI", 8), tags="anim")

        # --- Region rows (compact 26 px each to fit 15 regions) ---
        y = 160
        for region in sorted(regions.values(), key=lambda r: r.population_m, reverse=True):
            # Colour swatch + name + population + balance
            self._c.create_rectangle(x0, y - 1, x0 + 7, y + 9,
                                     fill=region.color, outline="", tags="anim")
            balance = region.incoming - region.outgoing
            bal_col = "#52b788" if balance >= 0 else "#e76f51"
            bal_str = f" {balance:+.0f}" if abs(balance) >= 0.05 else ""
            self._c.create_text(x0 + 11, y + 4, anchor="w",
                                text=region.name,
                                fill=TEXT_PRIMARY, font=("Segoe UI", 8), tags="anim")
            self._c.create_text(right, y + 4, anchor="e",
                                text=f"{region.population_m:.0f}{bal_str}",
                                fill=bal_col if bal_str else TEXT_MUTED,
                                font=("Consolas", 7), tags="anim")

            # 5 mini bars: economy / climate / stability / openness / gini
            bw = (bar_w - 8) // 5
            for col_i, (value, bar_color) in enumerate((
                (region.economy,        "#52b788"),
                (region.climate,        "#90e0ef"),
                (region.stability,      "#ffd166"),
                (region.border_openness,"#c77dff"),
                (region.gini,           "#e76f51"),
            )):
                bx = x0 + col_i * (bw + 2)
                by = y + 13
                self._c.create_rectangle(bx, by, bx + bw, by + 3,
                                         fill=PANEL_LINE, outline="", tags="anim")
                self._c.create_rectangle(bx, by, bx + int(bw * value), by + 3,
                                         fill=bar_color, outline="", tags="anim")
            y += 26

        # --- Active events ---
        self._c.create_line(x0, y, right, y, fill=PANEL_LINE, width=1, tags="anim")
        y += 14
        self._c.create_text(x0, y, anchor="w", text="AKTYWNE ZDARZENIA",
                            fill=TEXT_MUTED, font=("Segoe UI", 8), tags="anim")
        y += 16

        displayed = active_events[:3]   # limit to 3 to leave room for charts
        if not displayed:
            self._c.create_text(x0, y, anchor="w", text="Brak aktywnych zdarzeń",
                                fill=_blend(PANEL_BG, TEXT_MUTED, 0.5),
                                font=("Segoe UI", 8), tags="anim")
            y += 16
        else:
            for ev in displayed:
                rname = regions[ev.region_key].name if ev.region_key in regions else ev.region_key
                days_left = ev.end_day - simulation_day
                self._c.create_rectangle(x0, y - 5, x0 + 8, y + 5,
                                         fill=ev.event_type.color, outline="", tags="anim")
                self._c.create_text(x0 + 13, y, anchor="w",
                                    text=f"{ev.event_type.name}  –  {rname}",
                                    fill=ev.event_type.color,
                                    font=("Segoe UI", 8), tags="anim")
                self._c.create_text(right, y, anchor="e",
                                    text=f"{days_left} dni",
                                    fill=TEXT_MUTED, font=("Consolas", 7), tags="anim")
                y += 17
            if len(active_events) > 3:
                self._c.create_text(x0, y, anchor="w",
                                    text=f"+ {len(active_events) - 3} więcej...",
                                    fill=TEXT_MUTED, font=("Segoe UI", 8), tags="anim")
                y += 16

        # Speed slider label (the Scale widget itself is owned by App)
        self._c.create_line(x0, WINDOW_HEIGHT - 68, right, WINDOW_HEIGHT - 68,
                            fill=PANEL_LINE, width=1, tags="anim")
        self._c.create_text(x0, WINDOW_HEIGHT - 56, anchor="w",
                            text="PRĘDKOŚĆ SYMULACJI",
                            fill=TEXT_MUTED, font=("Segoe UI", 8), tags="anim")
        self._c.create_text(right, WINDOW_HEIGHT - 56, anchor="e",
                            text=f"x{speed:.1f}",
                            fill=TEXT_PRIMARY, font=("Consolas", 9, "bold"), tags="anim")

    # ------------------------------------------------------------------
    # Global charts (world population + flow volume sparklines)
    # ------------------------------------------------------------------

    def _draw_global_charts(
        self,
        world_pop: list[tuple[int, float]] | None,
        flow_vol: list[tuple[int, float]] | None,
    ) -> None:
        x0    = MAP_WIDTH + 24
        right = WINDOW_WIDTH - 18
        cw    = right - x0           # chart width
        ch    = 22                   # chart height each
        # Positioned just above the speed divider line
        base_y = WINDOW_HEIGHT - 130

        self._c.create_line(x0, base_y - 8, right, base_y - 8,
                            fill=PANEL_LINE, width=1, tags="anim")
        self._c.create_text(x0, base_y - 1, anchor="w",
                            text="STAT GLOBALNE",
                            fill=TEXT_MUTED, font=("Segoe UI", 8), tags="anim")

        for idx, (series, label, color) in enumerate((
            (world_pop, "Populacja świata (mln)",   "#4895ef"),
            (flow_vol,  "Zakażeni łącznie (mln) ▲", "#e63946"),
        )):
            cy = base_y + 14 + idx * (ch + 18)
            self._c.create_text(x0, cy - 1, anchor="w", text=label,
                                fill=TEXT_MUTED, font=("Consolas", 6), tags="anim")
            cy += 8
            # Background trough
            self._c.create_rectangle(x0, cy, x0 + cw, cy + ch,
                                     fill=OCEAN_BOTTOM, outline=PANEL_LINE, width=1,
                                     tags="anim")
            if not series or len(series) < 2:
                self._c.create_text(x0 + cw // 2, cy + ch // 2,
                                    text="za mało danych", fill=TEXT_MUTED,
                                    font=("Consolas", 6), tags="anim")
                continue

            vals = [v for _, v in series]
            lo, hi = min(vals), max(vals)
            if hi == lo:
                hi = lo + 0.1
            n = len(series)

            def _sx(i: int, _cw: int = cw) -> float:
                return x0 + i / (n - 1) * _cw

            def _sy(v: float, _cy: int = cy, _ch: int = ch) -> float:
                return _cy + _ch - (v - lo) / (hi - lo) * _ch

            # Fill polygon
            fill_pts: list[float] = [x0, cy + ch]
            for i, (_, v) in enumerate(series):
                fill_pts.extend((_sx(i), _sy(v)))
            fill_pts.extend([x0 + cw, cy + ch])
            fill_color = _blend(OCEAN_BOTTOM, color, 0.25)
            self._c.create_polygon(fill_pts, fill=fill_color, outline="", tags="anim")

            # Line
            line_pts: list[float] = []
            for i, (_, v) in enumerate(series):
                line_pts.extend((_sx(i), _sy(v)))
            self._c.create_line(line_pts, fill=color, width=1.5, smooth=True, tags="anim")

            # Latest value
            self._c.create_text(
                x0 + cw - 2, cy + 2, anchor="ne",
                text=f"{vals[-1]:,.0f}",
                fill=color, font=("Consolas", 7, "bold"), tags="anim",
            )

    # ------------------------------------------------------------------
    # Tooltip
    # ------------------------------------------------------------------

    def _draw_tooltip(
        self,
        regions: dict[str, Region],
        active_events: list[ActiveEvent],
        region_key: str,
    ) -> None:
        region = regions[region_key]
        region_events = [ev for ev in active_events if ev.region_key == region_key]

        # Carrying capacity / overpopulation line (shown only when cap is set)
        overp_line: str = ""
        overp_color: str = TEXT_MUTED
        if region.carrying_capacity_m > 0:
            ratio = region.population_m / region.carrying_capacity_m
            pct = ratio * 100
            if ratio > 1.35:
                overp_color = "#e63946"
            elif ratio > 1.05:
                overp_color = "#f4a261"
            else:
                overp_color = "#52b788"
            overp_line = f"Pojemność:    {region.carrying_capacity_m:.0f} mln  ({pct:.0f}%)"

        i_frac = region.infectious_fraction
        seir_color = (
            "#e63946" if i_frac > 0.05 else
            "#f4a261" if i_frac > 0.01 else
            "#52b788"
        )
        seir_lines = [
            (f"Podatni  (S): {region.susceptible_m:.1f} mln ({region.susceptible_m / region.population_m:.0%})",  TEXT_MUTED),
            (f"Narażeni (E): {region.exposed_m:.2f} mln",                                                          TEXT_MUTED),
            (f"Zakażeni (I): {region.infectious_m:.2f} mln ({i_frac:.2%})",                                        seir_color),
            (f"Ozdrowiał(R): {region.recovered_m:.1f} mln",                                                        "#52b788"),
        ] if region.population_m > 0 else []

        extra_lines = (1 if overp_line else 0) + len(seir_lines)
        tw, th = 260, 130 + len(region_events) * 14 + extra_lines * 12
        x = min(region.x + 30, MAP_WIDTH - tw - 6)
        y = max(6, region.y - th - 6)

        self._c.create_rectangle(x + 3, y + 3, x + tw + 3, y + th + 3,
                                 fill="#020a10", outline="", tags="anim")
        self._c.create_rectangle(x, y, x + tw, y + th,
                                 fill="#07121d", outline="#26445b", width=1, tags="anim")
        self._c.create_rectangle(x, y, x + 4, y + th,
                                 fill=region.color, outline="", tags="anim")
        self._c.create_text(x + 10, y + 14, anchor="w", text=region.name,
                            fill=TEXT_PRIMARY, font=("Segoe UI Semibold", 11), tags="anim")

        gini_color = (
            "#e63946" if region.gini > 0.50 else
            "#f4a261" if region.gini > 0.40 else
            "#52b788"
        )
        lines = [
            (f"Populacja:    {region.population_m:.1f} mln", TEXT_MUTED),
            (f"Podatność:    {region.attractiveness:.3f}",    TEXT_MUTED),
            (f"Służba zdr.:  {region.economy:.2f}",           TEXT_MUTED),
            (f"Sanitacja:    {region.climate:.2f}",           TEXT_MUTED),
            (f"Zarządzanie:  {region.stability:.2f}",         TEXT_MUTED),
            (f"Izolacja:     {region.border_openness:.2f}",   TEXT_MUTED),
            (f"Młodzi:       {region.youth_ratio:.0%}",       TEXT_MUTED),
            (f"Gini:         {region.gini:.2f}",              gini_color),
        ]
        if overp_line:
            lines.append((overp_line, overp_color))
        lines.extend(seir_lines)

        for i, (line, color) in enumerate(lines):
            self._c.create_text(x + 14, y + 32 + i * 12, anchor="w",
                                text=line, fill=color,
                                font=("Consolas", 8), tags="anim")

        if region_events:
            ey = y + 32 + len(lines) * 12 + 4
            for ev in region_events:
                self._c.create_rectangle(x + 14, ey - 4, x + 20, ey + 5,
                                         fill=ev.event_type.color, outline="", tags="anim")
                self._c.create_text(x + 26, ey, anchor="w",
                                    text=ev.event_type.name,
                                    fill=ev.event_type.color,
                                    font=("Consolas", 8), tags="anim")
                ey += 14
