# utils/agents/intent_agent.py
"""
Intent Understanding Agent.
Converts multilingual natural voice commands (English, Telugu, Hindi, Tenglish)
into structured JSON schemas while merging existing session memory and clarifying
missing details without re-asking already answered slots.

Priority:
1. Local Ollama (when configured/running) or Google Gemini (`google-genai`)
2. Deterministic multilingual rule-based extractor (zero-API fallback)
"""

import json
import re
from typing import Any, Dict, List, Optional

from services.ollama_service import ollama_chat_json
from utils.agents.base import BaseTravelAgent, AgentResult, normalize_lang
from utils.location_autocomplete import resolve_canonical_place
from utils.speech_services import read_env_secret


_WORD_NUMS = {
    "one": 1, "oka": 1, "okati": 1, "ek": 1,
    "two": 2, "rendu": 2, "do": 2,
    "three": 3, "moodu": 3, "teen": 3,
    "four": 4, "naalugu": 4, "nalugu": 4, "char": 4, "chaar": 4,
    "five": 5, "aidu": 5, "paanch": 5,
    "six": 6, "aaru": 6, "chhe": 6,
    "seven": 7, "edu": 7, "saat": 7,
    "ten": 10, "padi": 10, "das": 10,
}

_PROVIDER_NAMES = ["Rapido", "Uber", "Ola", "Grab", "Lyft", "Bolt"]


class IntentUnderstandingAgent(BaseTravelAgent):
    """Converts conversational travel speech into structured JSON intent payloads."""

    agent_name = "IntentUnderstandingAgent"

    @staticmethod
    def _normalize_numbers(text: str) -> str:
        out = text
        for word, val in _WORD_NUMS.items():
            out = re.sub(rf"\b{word}\b", str(val), out, flags=re.IGNORECASE)
        return out

    @staticmethod
    def _detect_action_mode(low: str) -> str:
        if any(k in low for k in ("book", "reserve", "open its official", "open official")):
            return "booking_assistance"
        if any(k in low for k in ("compare", "comparison", "cheapest", "lowest")):
            return "compare"
        if any(k in low for k in ("estimate", "approx")):
            return "estimate"
        return "search"

    @staticmethod
    def _extract_deterministic(message: str, active_plan: Optional[dict] = None, ride_state: Optional[dict] = None, language: str = "en-IN") -> Dict[str, Any]:
        clean = re.sub(r"\s+", " ", str(message or "").strip())
        low = clean.lower()
        norm = IntentUnderstandingAgent._normalize_numbers(low)
        active = active_plan or {}
        rstate = ride_state or {}

        # Extract providers explicitly mentioned
        providers = [p for p in _PROVIDER_NAMES if re.search(rf"\b{re.escape(p.lower())}\b", low)]

        # Extract numeric slots
        days = None
        m_days = re.search(r"\b(\d{1,2})[-\s]*(?:day|days|night|nights|rojulu|roju|din)\b", norm)
        if m_days:
            days = max(1, min(30, int(m_days.group(1))))

        travelers = None
        m_pax = re.search(r"\b(\d{1,2})\s*(?:people|persons?|pax|friends?|members?|travelers?|travellers?|guests?|mandi|log)\b", norm)
        if m_pax:
            travelers = max(1, min(100, int(m_pax.group(1))))

        budget = None
        m_bud = re.search(r"(?:₹|rs\.?|inr|budget|under|within|ki)\s*([\d,]{3,9})\b", norm)
        if m_bud:
            try:
                val = int(m_bud.group(1).replace(",", ""))
                if val >= 200:
                    budget = val
            except ValueError:
                pass

        # Extract date references
        travel_date = None
        if "tomorrow" in low or "repu" in low or "kal" in low:
            travel_date = "tomorrow"
        elif "today" in low or "eeroju" in low or "aaj" in low:
            travel_date = "today"

        # Extract route endpoints ("from X to Y" or Tenglish "X nunchi Y ki")
        pickup = None
        destination = None
        m_te_route = re.search(
            r"(?:triptics[,\s]+)?([a-z\s]{2,45}?)\s+(?:nunchi|nundi|se)\s+([a-z\s]{2,45}?)\s+(?:ki|ku|ke|varaku|ko|tak)\b",
            clean,
            re.IGNORECASE,
        )
        if m_te_route:
            pickup = m_te_route.group(1).strip(" ,.")
            destination = m_te_route.group(2).strip(" ,.")

        if not pickup or not destination:
            m_en_route = re.search(
                r"\bfrom\s+(.+?)\s+to\s+([a-z0-9\s,&'-]{2,50}?)(?:\s+(?:for|with|within|by|using|via|cheapest|ride|cab|in|on)\b|[.?!,]|$)",
                clean,
                re.IGNORECASE,
            )
            if m_en_route:
                pk_cand = m_en_route.group(1).strip(" ,.")
                if "my current location" in pk_cand.lower() or "current location" in pk_cand.lower():
                    pickup = "CURRENT_LOCATION"
                else:
                    pickup = pk_cand
                destination = m_en_route.group(2).strip(" ,.")

        if not destination:
            m_to = re.search(r"\b(?:to|near|in|for|at)\s+([A-Za-z][A-Za-z\s]{2,36}?)(?:\s+(?:for|within|with|day|days|today|tomorrow|yesterday)\b|[.?!,]|$)", clean)
            if m_to:
                cand = m_to.group(1).strip(" ,.")
                if cand.lower() not in ("my trip diary", "trip diary", "the cheapest", "this location", "my destination"):
                    destination = cand

        if pickup and pickup != "CURRENT_LOCATION":
            pickup = resolve_canonical_place(pickup)
        if destination:
            destination = resolve_canonical_place(destination)

        # Infer city context cleanly
        city = ""
        combined_places = f"{pickup or ''} {destination or ''} {low}".lower()
        for cname, norm_city in (
            ("vizag", "Visakhapatnam"),
            ("visakhapatnam", "Visakhapatnam"),
            ("rk beach", "Visakhapatnam"),
            ("araku", "Araku"),
            ("hyderabad", "Hyderabad"),
            ("vijayawada", "Vijayawada"),
            ("tirupati", "Tirupati"),
            ("goa", "Goa"),
            ("bengaluru", "Bengaluru"),
            ("bangalore", "Bengaluru"),
        ):
            if cname in combined_places:
                city = norm_city
                break
        if not city:
            city = rstate.get("city") or active.get("destination") or ""

        # Classify primary intent
        preference = "lowest_price" if any(w in low for w in ("cheap", "cheapest", "lowest", "affordable", "budget")) else "best_suitable"
        action_mode = IntentUnderstandingAgent._detect_action_mode(low)

        is_ride = bool(providers) or any(w in low for w in ("cab", "cabs", "ride", "rides", "auto", "bike", "taxi", "rapido", "uber", "ola"))
        is_hotel = any(w in low for w in ("hotel", "hotels", "stay", "stays", "resort", "room"))
        is_weather = any(w in low for w in ("weather", "temperature", "rain", "forecast", "climate"))
        is_expense_add = any(w in low for w in ("add ", "log ", "record ", "spent ")) and (budget is not None or bool(re.search(r"₹\s*\d+|\d+\s*rupees|\brs\b", low)))
        is_expense_sum = any(w in low for w in ("how much", "spent so far", "expense summary", "remaining budget"))
        is_diary_save = "save" in low and ("diary" in low or "trip" in low)
        is_modify = any(w in low for w in ("change my", "switch", "modify", "update my", "reduce", "second-day", "destination to"))
        is_transport = any(w in low for w in ("cheapest transportation", "train", "bus", "flight", "travel option")) and not is_ride
        is_plan = any(w in low for w in ("plan", "itinerary", "trip")) and not is_ride and not is_hotel and not is_diary_save
        is_discovery = any(w in low for w in ("attractions", "places near", "tourist", "beautiful places", "spots", "visit")) and not is_plan and not is_ride

        if is_ride:
            intent = "compare_rides" if (len(providers) > 1 or "compare" in low) else "search_rides"
        elif is_hotel:
            intent = "search_hotels"
        elif is_weather:
            intent = "check_weather"
        elif is_expense_add:
            intent = "add_expense"
        elif is_expense_sum:
            intent = "expense_summary"
        elif is_diary_save:
            intent = "save_trip_to_diary"
        elif is_modify:
            intent = "modify_trip"
        elif is_transport:
            intent = "compare_transport"
        elif is_discovery:
            intent = "discover_attractions"
        elif is_plan:
            intent = "plan_trip"
        else:
            intent = "general_travel"

        # Fill missing ride context from TravelMemory when user says "this location" / "my destination"
        if not destination and ("my destination" in low or "this location" in low):
            destination = rstate.get("destination") or active.get("destination")
        if not pickup and "this location" in low:
            pickup = rstate.get("pickup_location")

        missing_fields: List[str] = []
        if intent in ("search_rides", "compare_rides"):
            if not pickup:
                missing_fields.append("pickup")
            if not destination:
                missing_fields.append("destination")

        return {
            "intent": intent,
            "pickup": pickup,
            "destination": destination,
            "city": city,
            "date": travel_date,
            "days": days or active.get("days"),
            "travelers": travelers or active.get("travelers"),
            "budget": budget or active.get("budget"),
            "providers": providers or (["Rapido", "Ola", "Uber"] if intent in ("search_rides", "compare_rides") else []),
            "vehicle_type": "bike" if "bike" in low else ("auto" if "auto" in low else ("xl" if "xl" in low or "suv" in low else "")),
            "preference": preference,
            "action_mode": action_mode,
            "language": normalize_lang(language),
            "missing_fields": missing_fields,
            "ai_engine": "deterministic",
        }

    @staticmethod
    def extract(
        message: str,
        active_plan: Optional[dict] = None,
        ride_state: Optional[dict] = None,
        language: str = "en-IN",
        use_local_ollama: bool = True,
    ) -> Dict[str, Any]:
        """Extracts structured travel intent JSON with Ollama local-first support and deterministic fallback."""
        baseline = IntentUnderstandingAgent._extract_deterministic(message, active_plan, ride_state, language)

        if use_local_ollama:
            sys_prompt = (
                "Extract structured travel intent JSON from this English, Telugu, Hindi, or Tenglish command. "
                "Never translate city/place names inaccurately. Return ONLY JSON with keys: "
                "intent, pickup, destination, city, date, days, travelers, budget, providers (array), "
                "vehicle_type, preference, action_mode."
            )
            prompt = json.dumps({
                "message": message,
                "active_plan": {k: (active_plan or {}).get(k) for k in ("starting_city", "destination", "days", "travelers", "budget")},
                "ride_state": {k: (ride_state or {}).get(k) for k in ("city", "pickup_location", "destination", "passenger_count")},
            }, ensure_ascii=False)
            oll = ollama_chat_json(prompt, sys_prompt, timeout_sec=6.0)
            if isinstance(oll, dict) and oll.get("intent"):
                merged = dict(baseline)
                for k in ("intent", "pickup", "destination", "city", "date", "days", "travelers", "budget", "providers", "vehicle_type", "preference", "action_mode"):
                    if oll.get(k) not in (None, "", []):
                        merged[k] = oll[k]
                if merged.get("pickup") and merged["pickup"] != "CURRENT_LOCATION":
                    merged["pickup"] = resolve_canonical_place(str(merged["pickup"]))
                if merged.get("destination"):
                    merged["destination"] = resolve_canonical_place(str(merged["destination"]))
                merged["ai_engine"] = f"ollama:{oll.get('_ollama_model', 'qwen')}"
                return merged

        return baseline

    def run(self, context: Dict[str, Any]) -> AgentResult:
        msg = str(context.get("message") or "").strip()
        structured = self.extract(
            msg,
            active_plan=context.get("active_plan"),
            ride_state=context.get("ride_state"),
            language=context.get("language", "en-IN"),
            use_local_ollama=bool(context.get("use_local_ollama", True)),
        )
        return AgentResult(
            agent_name=self.agent_name,
            success=True,
            summary=f"Understood intent `{structured['intent']}` ({structured.get('ai_engine')}).",
            data=structured,
            tasks=[{"agent": self.agent_name, "step": f"Extracted structured intent: {structured['intent']}", "status": "done"}],
        )
