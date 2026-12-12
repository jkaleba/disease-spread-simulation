"""Global constants: window geometry, colours, projection, and timing.

Layout constants are initialised to safe defaults and then overwritten by
``setup()`` which is called from main.py *before* any other module is imported,
so every subsequent ``from simulation.config import X`` receives the correct
screen-aware value.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Window & layout  (defaults; overwritten by setup() at startup)
# ---------------------------------------------------------------------------
WINDOW_WIDTH:  int = 1440
WINDOW_HEIGHT: int = 860
MAP_WIDTH:     int = 1060
SIDEBAR_WIDTH: int = 380

# ---------------------------------------------------------------------------
# Timing
# ---------------------------------------------------------------------------
FPS: int = 30
TICK_INTERVAL: float = 0.14   # real-time seconds between simulation steps
DAYS_PER_TICK: int = 3
# Per-tick rates were originally calibrated for 15-day ticks. TICK_SCALE rescales
# every per-tick probability / increment so behaviour stays the same in CALENDAR
# time regardless of tick length (SEIR itself integrates day-by-day already).
TICK_SCALE: float = DAYS_PER_TICK / 15.0

# ---------------------------------------------------------------------------
# Map projection (equirectangular / Plate Carrée)
# ---------------------------------------------------------------------------
MAP_LAT_MAX: float = 85.0
MAP_LAT_MIN: float = -70.0

# ---------------------------------------------------------------------------
# Colour palette
# ---------------------------------------------------------------------------
BACKGROUND   = "#081623"
OCEAN_TOP    = "#0e2235"
OCEAN_BOTTOM = "#08161f"
LAND_FILL    = "#1b3a2c"
LAND_OUTLINE = "#274f3b"
GRATICULE    = "#112030"
ROUTE_COLOR  = "#3a6fa8"
FLOW_COLOR   = "#89b7ff"
TEXT_PRIMARY = "#eff7ff"
TEXT_MUTED   = "#6a8fa8"
PANEL_BG     = "#0b1925"
PANEL_LINE   = "#162636"


# ---------------------------------------------------------------------------
# Screen-aware setup — call once in main.py before importing ui/simulation
# ---------------------------------------------------------------------------

def setup(screen_w: int, screen_h: int, taskbar_h: int = 48) -> None:
    """Recalculate layout constants to fit the physical screen.

    Must be called *before* importing ui.app or ui.renderer so that their
    module-level ``from simulation.config import ...`` statements pick up the
    correct values.
    """
    global WINDOW_WIDTH, WINDOW_HEIGHT, MAP_WIDTH, SIDEBAR_WIDTH

    usable_h = max(600, screen_h - taskbar_h)
    sidebar  = max(320, min(440, int(screen_w * 0.265)))

    WINDOW_WIDTH  = screen_w
    WINDOW_HEIGHT = usable_h
    SIDEBAR_WIDTH = sidebar
    MAP_WIDTH     = screen_w - sidebar
