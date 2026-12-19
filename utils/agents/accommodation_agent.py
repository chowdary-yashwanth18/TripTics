# ============================================================
# utils/agents/accommodation_agent.py  -  Accommodation Research
# ============================================================
"""Researches verified stays, filters by per-night budget, and suggests regional booking apps."""

import math
from utils.agents.base import AgentResult, BaseTravelAgent
from utils.hotel_apps import get_country_hotel_info
from utils.hotel_generator import generate_hotels


class AccommodationResearchAgent(BaseTravelAgent):
    """Finds verified hotels/resorts sized to group count and nightly budget cap."""

    agent_name = "AccommodationResearchAgent"

    def run(self, context):
        location = (context.get("destination") or "Araku").strip()
        if location.lower() in ("all", "anywhere", "anywhere in the world"):
            location = "Hyderabad"
        days = max(1, min(30, int(context.get("days") or 3)))
        travelers = max(1, min(100, int(context.get("travelers") or 2)))
        budget = max(500, int(context.get("budget") or 15000))

        nights = max(1, days - 1)
        rooms = math.ceil(travelers / 2.0)
        # Allocate ~35% of budget toward accommodation when user lowers/sets budget
        nightly_cap = max(800, int((budget * 0.38) / (nights * rooms)))

        stays = generate_hotels(location)
        country_info = get_country_hotel_info(location)
        if not stays:
            return AgentResult(
                agent_name=self.agent_name,
                success=False,
                summary=f"No verified stays found directly for {location}.",
                tasks=[{"agent": self.agent_name, "step": f"Search stays in {location}", "status": "failed"}],
            )

        within_cap = [s for s in stays if float(s.get("price") or 0) <= nightly_cap]
        ranked = sorted(within_cap or stays, key=lambda s: (float(s.get("price") or 99999), -float(s.get("rating") or 0)))
        picks = ranked[:3]
        apps = [a.get("name") for a in country_info.get("apps", [])[:3] if a.get("name")]

        lines = [
            f"### 🏨 Stay Research for **{location}** ({rooms} room{'s' if rooms > 1 else ''}, target ≤ ₹{nightly_cap:,}/night)"
        ]
        for idx, h in enumerate(picks, 1):
            p = int(float(h.get("price") or 0))
            rating = h.get("rating") or "Verified"
            lines.append(
                f"{idx}. **{h.get('name')}** — **₹{p:,}/night** (★ {rating}) • {h.get('address', location)}"
            )
        if apps:
            lines.append(f"* **Book Directly On:** {', '.join(apps)}")

        best = picks[0]
        speech = (
            f"In {location}, your hotel target is under rupees {nightly_cap:,} per night for {rooms} room. "
            f"Best fit is {best.get('name')} at rupees {int(float(best.get('price') or 0)):,} per night."
        )

        return AgentResult(
            agent_name=self.agent_name,
            success=True,
            summary="\n".join(lines),
            speech_summary=speech,
            data={
                "location": location,
                "rooms_needed": rooms,
                "nightly_cap": nightly_cap,
                "recommended_stays": picks,
                "booking_apps": apps,
            },
            tasks=[
                {"agent": self.agent_name, "step": f"Scanned {len(stays)} stays in {location}", "status": "done"},
                {"agent": self.agent_name, "step": f"Matched stays within ₹{nightly_cap:,}/night", "status": "done"},
            ],
        )
