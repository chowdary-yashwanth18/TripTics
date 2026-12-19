# ============================================================
# utils/agents/discovery_agent.py  -  Destination Discovery Agent
# ============================================================
"""Searches and compares destinations & attractions using TripTics datasets and Places API."""

from utils.agents.base import AgentResult, BaseTravelAgent, canonical_place_name, select_fast_candidate_df
from utils.data_loader import load_destinations
from utils.destination_guide import get_destination_master_guide
from utils.places_api import get_tourist_attractions
from utils.recommender import recommend_destinations


class DestinationDiscoveryAgent(BaseTravelAgent):
    """Discovers best-fit destinations, compares top options, and lists verified attractions."""

    agent_name = "DestinationDiscoveryAgent"

    def run(self, context):
        starting_city = (context.get("starting_city") or context.get("home_city") or "Hyderabad").strip()
        destination = (context.get("destination") or "all").strip()
        days = max(1, min(30, int(context.get("days") or 3)))
        travelers = max(1, min(100, int(context.get("travelers") or 2)))
        budget = max(500, int(context.get("budget") or 20000))
        travel_style = (context.get("travel_style") or "all").strip() or "all"

        work_df = select_fast_candidate_df(
            load_destinations(),
            destination=destination,
            budget=budget,
            days=days,
            travelers=travelers,
            travel_style=travel_style,
        )

        rec_data = recommend_destinations(
            work_df,
            budget=budget,
            days=days,
            travelers=travelers,
            trip_type=travel_style,
            target_state=destination,
            starting_city=starting_city,
        )
        pool = (rec_data.get("matches") or rec_data.get("alternatives") or [])[:4]

        if not pool:
            return AgentResult(
                agent_name=self.agent_name,
                success=False,
                summary=f"No matching destinations found for '{destination}' under ₹{budget:,}.",
                tasks=[{"agent": self.agent_name, "step": "Scan destination catalog", "status": "failed"}],
            )

        lead = pool[0]
        lead_name = canonical_place_name(lead["Destination"])
        guide = get_destination_master_guide(lead_name, lead["State"], days=days)
        spots_dict = guide.get("tourist_spots", {})
        curated_names = []
        for cat_list in spots_dict.values():
            if isinstance(cat_list, list):
                for item in cat_list:
                    nm = item.get("name") if isinstance(item, dict) else str(item)
                    if nm and nm not in curated_names:
                        curated_names.append(nm)

        if len(curated_names) < 4:
            try:
                api_attr = get_tourist_attractions(lead["Destination"], limit=6)
                for a in api_attr or []:
                    nm = a.get("name")
                    if nm and nm not in curated_names:
                        curated_names.append(nm)
            except Exception:
                pass

        lines = [f"### 🧭 Top Destination Options (from {starting_city}, Budget ₹{budget:,})"]
        for idx, item in enumerate(pool[:3], 1):
            badge = "✅ Fits Budget" if item["Total_Cost"] <= budget else "💡 Stretch"
            lines.append(
                f"{idx}. **{item['Destination']}, {item['State']}** ({item.get('Type', '').title()}) — "
                f"**₹{item['Total_Cost']:,}** ({badge})"
            )
        if curated_names:
            lines.append(f"\n**Must-Visit Spots in {lead_name}:** {', '.join(curated_names[:6])}")

        speech = (
            f"I found {len(pool)} top options within rupees {budget:,}. "
            f"Best match is {lead_name} at rupees {lead['Total_Cost']:,} with top attractions like "
            + (", ".join(curated_names[:3]) if curated_names else lead_name)
            + "."
        )

        return AgentResult(
            agent_name=self.agent_name,
            success=True,
            summary="\n".join(lines),
            speech_summary=speech,
            data={
                "options": pool,
                "lead_destination": lead_name,
                "top_attractions": curated_names[:8],
            },
            tasks=[
                {"agent": self.agent_name, "step": f"Compared {len(pool)} destination(s)", "status": "done"},
                {"agent": self.agent_name, "step": f"Collected {len(curated_names[:8])} verified attractions", "status": "done"},
            ],
        )
