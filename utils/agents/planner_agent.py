# ============================================================
# utils/agents/planner_agent.py  -  Autonomous Travel Planner
# ============================================================
"""Calls TripTics recommender, destination guide, and rides engines to build or optimize multi-day plans."""

from utils.agents.base import AgentResult, BaseTravelAgent, canonical_place_name, select_fast_candidate_df
from utils.data_loader import load_destinations
from utils.destination_guide import get_destination_master_guide
from utils.recommender import recommend_destinations
from utils.rides import generate_ride_options
from utils.state_info import STATE_INFO


class TravelPlanningAgent(BaseTravelAgent):
    """Autonomous Travel Planning Agent generating complete itineraries & transit plans."""

    agent_name = "TravelPlanningAgent"

    def run(self, context):
        starting_city = (context.get("starting_city") or context.get("home_city") or "Hyderabad").strip()
        destination = (context.get("destination") or "all").strip()
        days = max(1, min(30, int(context.get("days") or 3)))
        travelers = max(1, min(100, int(context.get("travelers") or 2)))
        budget = max(500, int(context.get("budget") or 20000))
        trip_type = (context.get("travel_style") or "all").strip() or "all"

        df = select_fast_candidate_df(
            load_destinations(),
            destination=destination,
            budget=budget,
            days=days,
            travelers=travelers,
            travel_style=trip_type,
        )
        rec_data = recommend_destinations(
            df,
            budget=budget,
            days=days,
            travelers=travelers,
            trip_type=trip_type,
            budget_style="all",
            target_state=destination,
            starting_city=starting_city,
        )

        matches = rec_data.get("matches", [])
        alternatives = rec_data.get("alternatives", [])
        top_pick = (matches or alternatives or [None])[0]

        if not top_pick:
            return AgentResult(
                agent_name=self.agent_name,
                success=False,
                summary=f"Could not find routes for '{destination}' within ₹{budget:,}. Try expanding your destination or budget.",
                tasks=[{"agent": self.agent_name, "step": f"Search routes to {destination}", "status": "completed"}],
            )

        chosen_dest = canonical_place_name(top_pick["Destination"])
        chosen_state = top_pick["State"]
        req_low = destination.lower()
        # When user explicitly asks for a State/region (e.g. "Goa", "Kerala") rather than a sub-spot ("Palolem"),
        # keep the requested region/state name ("Goa") instead of narrowing down to one sub-beach.
        is_state_query = req_low not in ("all", "anywhere", "") and (
            any(req_low == s.lower() for s in STATE_INFO.keys()) or req_low == str(chosen_state).strip().lower()
        )
        if is_state_query and req_low != chosen_dest.lower():
            chosen_dest = str(chosen_state).strip()
        elif str(chosen_state).strip().lower() == chosen_dest.lower() and req_low not in ("all", "anywhere", ""):
            chosen_dest = canonical_place_name(destination).title() if destination.islower() else canonical_place_name(destination)
        guide = get_destination_master_guide(chosen_dest, chosen_state, days=days)
        itinerary = guide.get("enthusiastic_itinerary", [])
        rides_info = generate_ride_options(chosen_dest)

        within_budget = top_pick["Total_Cost"] <= budget
        status_tag = "Within Budget" if within_budget else f"Over Budget by ₹{top_pick['Total_Cost'] - budget:,}"

        lines = [
            f"### 🗺️ {days}-Day Itinerary Plan: **{chosen_dest}, {chosen_state}** ({status_tag})",
            f"* **Origin → Destination:** {starting_city} → {chosen_dest} ({top_pick.get('Distance_km', 0)} km)",
            f"* **Estimated Total ({travelers} travelers):** **₹{top_pick['Total_Cost']:,}** (Target: ₹{budget:,})",
            f"* **Breakdown:** Transit ₹{top_pick['Travel_Cost']:,} • Stay ₹{top_pick['Hotel_Cost']:,} • Food ₹{top_pick['Food_Cost']:,} • Local Travel ₹{top_pick['Local_Transport']:,}",
        ]
        if itinerary:
            lines.append("\n**Day-by-Day Schedule:**")
            for day_obj in itinerary[:days]:
                dnum = day_obj.get("day_number", 1)
                slot_titles = [s.get("title", "") for s in day_obj.get("slots", [])[:3] if s.get("title")]
                lines.append(f"* **Day {dnum}:** " + " → ".join(slot_titles))

        ride_names = [r.get("provider", r.get("name", "")) for r in rides_info.get("rides", [])[:3]]
        if ride_names:
            lines.append(f"* **Local Transit Options:** {', '.join(r for r in ride_names if r)}")

        speech = (
            f"I planned a {days}-day trip from {starting_city} to {chosen_dest} for {travelers} travelers. "
            f"Estimated total cost is rupees {top_pick['Total_Cost']:,}, which is "
            + ("within your budget." if within_budget else f"over budget by rupees {top_pick['Total_Cost'] - budget:,}.")
        )

        return AgentResult(
            agent_name=self.agent_name,
            success=True,
            summary="\n".join(lines),
            speech_summary=speech,
            data={
                "top_pick": top_pick,
                "matches_count": len(matches),
                "alternatives": alternatives[:3],
                "itinerary": itinerary[:days],
                "guide": guide,
                "within_budget": within_budget,
                "chosen_destination": chosen_dest,
                "chosen_state": chosen_state,
            },
            tasks=[
                {"agent": self.agent_name, "step": f"Evaluated {len(matches) + len(alternatives)} destination option(s)", "status": "done"},
                {"agent": self.agent_name, "step": f"Built {days}-day structured itinerary for {chosen_dest}", "status": "done"},
            ],
        )
