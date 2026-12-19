# ============================================================
# utils/agents/group_agent.py  -  Group Travel Coordination Agent
# ============================================================
"""Coordinates group room sizing, per-person budget splits, and Trip Diary sync."""

from datetime import date, timedelta
import math
from utils.agents.base import AgentResult, BaseTravelAgent
from utils.destination_guide import get_destination_master_guide
from utils.trip_tracker import create_or_update_trip, get_all_trips, get_trip_details


class GroupCoordinationAgent(BaseTravelAgent):
    """Handles group room allocation, equal cost splitting, celebration spots, and diary saving."""

    agent_name = "GroupCoordinationAgent"

    def run(self, context):
        destination = (context.get("destination") or "Araku").strip()
        if destination.lower() in ("all", "anywhere", "anywhere in the world"):
            destination = "Araku"
        starting_city = (context.get("starting_city") or context.get("home_city") or "Hyderabad").strip()
        travelers = max(1, min(100, int(context.get("travelers") or 2)))
        days = max(1, min(30, int(context.get("days") or 3)))
        total_cost = int(context.get("estimated_total") or context.get("budget") or 15000)
        sync_diary = bool(context.get("sync_to_diary"))

        rooms = math.ceil(travelers / 2.0)
        per_person = round(total_cost / travelers, 2)

        guide = get_destination_master_guide(destination, "", days=days)
        venues = [
            v.get("name") if isinstance(v, dict) else str(v)
            for v in guide.get("celebrations_venues", [])[:2]
        ]

        diary_trip_id = None
        diary_note = ""
        if sync_diary:
            all_trips = get_all_trips()
            match = next((t for t in all_trips if t.get("destination", "").lower() == destination.lower()), None)
            if match:
                diary_trip_id = match["id"]
            else:
                start_d = date.today().isoformat()
                end_d = (date.today() + timedelta(days=days)).isoformat()
                diary_trip_id = create_or_update_trip(
                    destination,
                    start_d,
                    end_d,
                    origin=starting_city,
                    travelers=travelers,
                    notes=f"Created by TripTics 2.0 Voice Agent ({days} days, budget ₹{total_cost:,})",
                )
            details = get_trip_details(diary_trip_id)
            diary_note = f"Saved to **Trip Diary** (ID `{diary_trip_id}`, current logged total: ₹{details.get('grand_total', 0):,.2f})."

        lines = [
            f"### 👥 Group Coordination ({travelers} Traveler{'s' if travelers > 1 else ''})",
            f"* **Hotel Room Sizing:** {rooms} double-sharing room{'s' if rooms > 1 else ''}",
            f"* **Fair Split Cost:** **₹{per_person:,.2f} / person** (from total ₹{total_cost:,})",
        ]
        if venues:
            lines.append(f"* **Group Hangout / Celebration Venues:** {', '.join(venues)}")
        if diary_note:
            lines.append(f"* **Trip Diary Sync:** {diary_note}")

        speech = (
            f"For {travelers} travelers, you need {rooms} rooms and the split is rupees {per_person:,.0f} per person."
            + (" Saved to your Trip Diary." if sync_diary else "")
        )

        return AgentResult(
            agent_name=self.agent_name,
            success=True,
            summary="\n".join(lines),
            speech_summary=speech,
            data={
                "travelers": travelers,
                "rooms": rooms,
                "per_person_cost": per_person,
                "group_venues": venues,
                "diary_trip_id": diary_trip_id,
            },
            tasks=[
                {"agent": self.agent_name, "step": f"Computed {rooms}-room layout & ₹{per_person:,.0f}/person split", "status": "done"},
            ] + ([{"agent": self.agent_name, "step": f"Synced plan to Trip Diary ({diary_trip_id})", "status": "done"}] if sync_diary else []),
        )
