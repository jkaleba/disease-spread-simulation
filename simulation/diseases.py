"""Disease parameter profiles — loader and active-disease state."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TypedDict

_PATH = Path(__file__).parent / "data" / "diseases.json"


class DiseaseProfile(TypedDict):
    display_name: str
    r0: float
    incubation_days: float
    infectious_days: float
    base_cfr: float
    vaccine_available_day: float
    vaccine_efficacy: float
    immunity_days: float
    vaccine_immunity_days: float
    seasonality: float
    description: str


_cache: dict[str, DiseaseProfile] | None = None


def _load() -> dict[str, DiseaseProfile]:
    global _cache
    if _cache is None:
        with _PATH.open(encoding="utf-8") as fh:
            raw: dict = json.load(fh)
        _cache = {k: v for k, v in raw.items() if not k.startswith("_")}
    return _cache


def all_diseases() -> dict[str, DiseaseProfile]:
    return _load()


def get_disease(key: str) -> DiseaseProfile:
    diseases = _load()
    if key not in diseases:
        raise KeyError(f"Unknown disease key '{key}'. Available: {list(diseases)}")
    return diseases[key]


def disease_keys() -> list[str]:
    return list(_load().keys())


DEFAULT_DISEASE = "covid19"
