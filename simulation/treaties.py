"""Bilateral and multilateral health cooperation agreements.

Each entry gives a pair of region keys and an openness bonus added to the
average border_openness when computing infection flows on that corridor.
Higher bonus = stronger disease-surveillance cooperation / vaccine sharing.
"""

from __future__ import annotations

# (frozenset of two region keys, openness_bonus, display name)
DEFAULT_TREATIES: list[tuple[frozenset[str], float, str]] = [
    # Trans-Atlantic health partnership
    (frozenset({"USA", "Western Europe"}),            0.22, "WHO / Partnerstwo Atlantyckie"),
    (frozenset({"Canada", "Western Europe"}),         0.20, "WHO / Partnerstwo Atlantyckie"),
    # Americas
    (frozenset({"USA", "Canada"}),                    0.30, "USMCA – Kooperacja Zdrowotna"),
    (frozenset({"USA", "Latin America"}),             0.22, "Ameryki – Wymiana Szczepionek"),
    (frozenset({"Canada", "Latin America"}),          0.14, "Ameryki – Nadzór Epidemiczny"),
    # Asia-Pacific
    (frozenset({"China", "Oceania"}),                 0.18, "APEC – Sieć Zdrowia"),
    (frozenset({"Japan Korea", "Oceania"}),           0.24, "APEC – Sieć Zdrowia"),
    (frozenset({"Southeast Asia", "Oceania"}),        0.20, "APEC – Sieć Zdrowia"),
    (frozenset({"China", "Southeast Asia"}),          0.18, "ASEAN+ – Centrum Chorób"),
    (frozenset({"China", "South Asia"}),              0.14, "ASEAN+ – Centrum Chorób"),
    (frozenset({"Japan Korea", "Southeast Asia"}),    0.16, "ASEAN+ – Centrum Chorób"),
    (frozenset({"Japan Korea", "South Asia"}),        0.10, "ASEAN – Nadzór Epidemiczny"),
    # EU-Africa / Mediterranean
    (frozenset({"Western Europe", "North Africa"}),   0.12, "Śródziemnomorski Pakt Zdrowotny"),
    (frozenset({"Western Europe", "Sub-Saharan Africa"}), 0.08, "UE-Afryka – Pomoc Medyczna"),
    (frozenset({"Western Europe", "Middle East"}),    0.06, "Śródziemnomorski Pakt Zdrowotny"),
    # Post-Soviet
    (frozenset({"Russia", "Central Asia"}),           0.18, "WNP – Koordynacja Epidemiczna"),
    (frozenset({"Russia", "Eastern Europe"}),         0.12, "WNP – Koordynacja Epidemiczna"),
    (frozenset({"Eastern Europe", "Western Europe"}), 0.20, "ECDC – Europejskie Centrum Chorób"),
]

# Quick lookup: pair → bonus
_BONUS: dict[frozenset[str], float] = {fs: bonus for fs, bonus, _ in DEFAULT_TREATIES}


def treaty_bonus(region_a: str, region_b: str) -> float:
    """Return openness bonus for the corridor between two regions (0 if none)."""
    return _BONUS.get(frozenset({region_a, region_b}), 0.0)


def treaty_name(region_a: str, region_b: str) -> str | None:
    """Return display name of any treaty between two regions, or None."""
    key = frozenset({region_a, region_b})
    for fs, _, name in DEFAULT_TREATIES:
        if fs == key:
            return name
    return None
