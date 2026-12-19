# ============================================================
# utils/agents/__init__.py  -  TripTics 2.0 Specialised Agents
# ============================================================
from utils.agents.accommodation_agent import AccommodationResearchAgent
from utils.agents.analytics_currency_agent import AnalyticsCurrencyAgent
from utils.agents.base import (
    SUPPORTED_LANGUAGES,
    AgentResult,
    BaseTravelAgent,
    normalize_lang,
    strip_markdown_for_speech,
)
from utils.agents.budget_guardian import BudgetGuardianAgent
from utils.agents.discovery_agent import DestinationDiscoveryAgent
from utils.agents.emergency_agent import EmergencyReplanningAgent
from utils.agents.group_agent import GroupCoordinationAgent
from utils.agents.orchestrator import orchestrate_voice_turn, parse_voice_intent
from utils.agents.planner_agent import TravelPlanningAgent

__all__ = [
    "SUPPORTED_LANGUAGES",
    "AgentResult",
    "BaseTravelAgent",
    "normalize_lang",
    "strip_markdown_for_speech",
    "TravelPlanningAgent",
    "BudgetGuardianAgent",
    "DestinationDiscoveryAgent",
    "AccommodationResearchAgent",
    "EmergencyReplanningAgent",
    "GroupCoordinationAgent",
    "AnalyticsCurrencyAgent",
    "orchestrate_voice_turn",
    "parse_voice_intent",
]
