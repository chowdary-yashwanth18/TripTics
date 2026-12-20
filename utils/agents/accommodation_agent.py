# ============================================================
# utils/agents/accommodation_agent.py  -  Accommodation Research
# ============================================================
"""Researches verified stays, filters by per-night budget, and suggests regional booking apps."""

import math
from urllib.parse import quote_plus
from utils.agents.base import AgentResult, BaseTravelAgent
from utils.hotel_apps import get_country_hotel_info
from utils.hotel_generator import generate_hotels


class AccommodationResearchAgent(BaseTravelAgent):
    """Finds verified hotels/resorts sized to group count and prepares live Google Hotels budget search."""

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
        if context.get("per_night_budget"):
            nightly_cap = max(500, budget)
        else:
            nightly_cap = max(800, int((budget * 0.38) / (nights * rooms)))

        google_hotels_url = (
            f"https://www.google.com/travel/hotels?q={quote_plus(f'best hotels in {location} under {nightly_cap} rupees')}"
        )

        stays = [s for s in generate_hotels(location) if not s.get("is_synthetic")]
        country_info = get_country_hotel_info(location)
        if not stays:
            return AgentResult(
                agent_name=self.agent_name,
                success=True,
                summary=(
                    f"### 🏨 Live Google Hotels Search for **{location}**\n"
                    f"No curated hotel dataset entries exist locally for **{location}**, so I avoided guessing placeholder properties. "
                    f"Use **Live Prices on Google** below for real-time rated stays and accurate prices around **₹{nightly_cap:,} per night** ({rooms} room{'s' if rooms > 1 else ''})."
                ),
                speech_summary=f"Opening live Google Hotels prices for {location} under rupees {nightly_cap:,} per night.",
                data={
                    "location": location,
                    "rooms_needed": rooms,
                    "nightly_cap": nightly_cap,
                    "recommended_stays": [],
                    "booking_apps": [a.get("name") for a in country_info.get("apps", [])[:3] if a.get("name")],
                    "google_hotels_url": google_hotels_url,
                },
                tasks=[{"agent": self.agent_name, "step": f"Prepared live Google Hotels query for {location}", "status": "done"}],
            )

        within_cap = [s for s in stays if float(s.get("price") or 0) <= nightly_cap]
        ranked = sorted(within_cap or stays, key=lambda s: (-float(s.get("rating") or 0), float(s.get("price") or 99999)))
        picks = ranked[:3]
        apps = [a.get("name") for a in country_info.get("apps", [])[:3] if a.get("name")]

        lines = [
            f"### 🏨 Top-Rated Stays in **{location}** ({rooms} room{'s' if rooms > 1 else ''} • budget target ₹{nightly_cap:,} per night)"
        ]
        for idx, h in enumerate(picks, 1):
            rating = h.get("rating") or "Verified"
            lines.append(
                f"{idx}. **{h.get('name')}** (★ {rating}) • {h.get('address', location)}"
            )
        lines.append(f"* **Accurate Live Prices:** Check live room tariffs under **₹{nightly_cap:,} per night** directly on **Google Hotels** via the card below.")
        if apps:
            lines.append(f"* **Also Compare On:** {', '.join(apps)}")

        best = picks[0]
        speech = (
            f"In {location}, top rated stays for {rooms} room include {best.get('name')} rated {best.get('rating') or 'verified'} stars. "
            f"Use the Google Hotels link to view accurate live prices under rupees {nightly_cap:,} per night."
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
                "google_hotels_url": google_hotels_url,
            },
            tasks=[
                {"agent": self.agent_name, "step": f"Scanned {len(stays)} stays in {location}", "status": "done"},
                {"agent": self.agent_name, "step": f"Prepared Google Hotels live price search (≤ ₹{nightly_cap:,}/night)", "status": "done"},
            ],
        )
