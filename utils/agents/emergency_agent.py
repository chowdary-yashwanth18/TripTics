# ============================================================
# utils/agents/emergency_agent.py  -  Travel Emergency & Replan
# ============================================================
"""Handles weather disruptions, indoor backups, nearby transit ATMs, and cab options."""

from utils.agents.base import AgentResult, BaseTravelAgent
from utils.atm_service import get_nearby_atms
from utils.destination_guide import get_destination_master_guide
from utils.rides import generate_ride_options
from utils.weather_service import get_weather_forecast


class EmergencyReplanningAgent(BaseTravelAgent):
    """Provides live weather safety checks, indoor fallback plans, and ATM/cab support."""

    agent_name = "EmergencyReplanningAgent"

    def run(self, context):
        location = (context.get("destination") or "Visakhapatnam").strip()
        if location.lower() in ("all", "anywhere", "anywhere in the world"):
            location = context.get("starting_city") or "Hyderabad"
        query_lower = (context.get("message") or "").lower()

        weather = {}
        try:
            weather = get_weather_forecast(location)
        except Exception:
            weather = {"condition": "Unavailable", "temp_max": "--", "temp_min": "--"}

        atms = get_nearby_atms(location)
        guide = get_destination_master_guide(location, "", days=2)
        rides = generate_ride_options(location)

        spots = guide.get("tourist_spots", {})
        indoor_spots = []
        for cat in ("temples", "culture_heritage", "shopping", "dining_cuisine"):
            for item in spots.get(cat, []) or []:
                nm = item.get("name") if isinstance(item, dict) else str(item)
                if nm:
                    indoor_spots.append(nm)

        cond_low = str(weather.get("condition", "")).lower()
        disruption = any(w in cond_low for w in ("rain", "storm", "thunder", "heavy")) or any(
            w in query_lower for w in ("rain", "storm", "delay", "cancel", "emergency", "missed", "medical", "backup", "indoor")
        )

        lines = [f"### 🚨 Travel Safety & Replanning Support for **{location}**"]
        lines.append(
            f"* **Weather Check:** {weather.get('icon', '🌤️')} {weather.get('condition', 'Clear')} "
            f"({weather.get('temp_max', '--')}°C / {weather.get('temp_min', '--')}°C)"
        )
        if disruption and indoor_spots:
            lines.append(f"* **Indoor / All-Weather Backup Spots:** {', '.join(indoor_spots[:4])}")
        elif indoor_spots:
            lines.append(f"* **Protected Indoor Stops Available:** {', '.join(indoor_spots[:3])}")

        atm_samples = []
        for hub in ("railway", "bus", "airport", "city"):
            hub_list = atms.get(hub, [])
            if isinstance(hub_list, list) and hub_list:
                first = hub_list[0]
                label = first.get("name") if isinstance(first, dict) else str(first)
                if label:
                    atm_samples.append(f"{hub.title()}: {label}")
        if atm_samples:
            lines.append(f"* **Nearest Verified ATMs:** {' | '.join(atm_samples[:3])}")

        ride_opts = [r.get("provider", r.get("name", "")) for r in rides.get("rides", [])[:3] if r]
        if ride_opts:
            lines.append(f"* **Instant Local Cabs / Rides:** {', '.join(r for r in ride_opts if r)}")

        speech = (
            f"Weather in {location} is {weather.get('condition', 'clear')}. "
            + (f"Safe indoor backup spots include {', '.join(indoor_spots[:2])}. " if indoor_spots else "")
            + (f"Nearest ATMs are mapped near the transit hubs." if atm_samples else "")
        )

        return AgentResult(
            agent_name=self.agent_name,
            success=True,
            summary="\n".join(lines),
            speech_summary=speech,
            data={
                "location": location,
                "weather": weather,
                "disruption_detected": disruption,
                "indoor_backups": indoor_spots[:5],
                "atms": atms,
            },
            tasks=[
                {"agent": self.agent_name, "step": f"Checked live weather & transit ATMs for {location}", "status": "done"},
                {"agent": self.agent_name, "step": "Prepared indoor/backup route options", "status": "done"},
            ],
        )
