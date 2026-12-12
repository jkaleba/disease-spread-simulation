"""Simulation package — pure logic, no UI dependencies."""

from simulation.engine import SimulationEngine
from simulation.models import InfectionFlow, Region

try:
    from simulation.mesa_model import DiseaseSpreadMesaModel, RegionAgent
except ModuleNotFoundError:  # pragma: no cover - optional until dependencies are installed
    DiseaseSpreadMesaModel = None  # type: ignore[assignment]
    RegionAgent = None  # type: ignore[assignment]

__all__ = [
    "DiseaseSpreadMesaModel",
    "InfectionFlow",
    "Region",
    "RegionAgent",
    "SimulationEngine",
]
