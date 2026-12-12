"""Downloads and caches the Natural Earth 110m countries GeoJSON."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

_CACHE_PATH = Path(__file__).parent / "data" / "world.geojson"

_URLS = [
    # Primary: Natural Earth official GitHub mirror
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson",
    # Fallback: geojson.xyz CDN
    "https://geojson.xyz/naturalearth-3.3.0/ne_110m_admin_0_countries.geojson",
]


def load_world_geojson() -> dict:
    """Return world countries GeoJSON, downloading and caching on first call."""
    if _CACHE_PATH.exists():
        with _CACHE_PATH.open(encoding="utf-8") as fh:
            return json.load(fh)
    return _download_and_cache()


def _download_and_cache() -> dict:
    last_error: Exception | None = None
    for url in _URLS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "disease-spread/0.1"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = resp.read()
            parsed: dict = json.loads(data)
            _CACHE_PATH.write_bytes(data)
            return parsed
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    raise RuntimeError(
        f"Could not download world map data. "
        f"Last error: {last_error}. "
        f"Check your internet connection and restart."
    )
