# integrations/hotel_adapter.py
"""
Hotel Provider Adapter wrapping TripTics curated hotel discovery & comparison
with strict data transparency classifications and official booking links.
"""

from typing import Any, Dict, List, Optional
from integrations.base_provider import (
    DataTransparencyStatus,
    IntegrationStatus,
    ProviderAdapter,
    ProviderCapabilities,
    utc_now_iso,
)


class HotelProviderAdapter(ProviderAdapter):
    provider_name = "TripTics Stays Directory"

    def get_capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider=self.provider_name,
            service_type="hotel",
            supported_capabilities=["curated_stay_search", "mode_ranking", "official_booking_links"],
            integration_type="deep_link",
            availability_status=IntegrationStatus.OFFICIAL_LINK_ONLY,
            authentication_requirements="No live OTA booking key configured; uses curated directory + official partner search links.",
            official_website="https://www.booking.com/",
            supported_locations=["193+ TripTics destinations & major cities"],
            supported_vehicle_categories=["Budget", "Mid-Range", "Luxury", "Resort"],
            fare_retrieval_capable=False,
            booking_link_capable=True,
            is_live_connected=False,
            limitation_note="Nightly prices and ratings are curated estimates unless marked verified; confirm live room availability on official partner site.",
        )

    def search_hotels(
        self,
        destination: str,
        mode: str = "best_value",
        max_price: Optional[int] = None,
        guests: int = 2,
        min_rating: float = 0.0,
        budget: int = 20000,
        days: int = 3,
    ) -> Dict[str, Any]:
        from utils.agents.tool_registry import _compute_hotel_recommendations

        stays, rooms, nights = _compute_hotel_recommendations(
            destination,
            mode=mode,
            max_price=max_price,
            guests=guests,
            min_rating=min_rating,
            budget=budget,
            days=days,
        )
        ts = utc_now_iso()
        enriched: List[Dict[str, Any]] = []
        for s in stays:
            item = dict(s)
            has_est = item.get("price_per_night") is not None
            item["transparency_status"] = (
                DataTransparencyStatus.ESTIMATED.value if has_est else DataTransparencyStatus.UNAVAILABLE.value
            )
            item["source"] = item.get("source") or "TripTics Curated Stay Directory"
            item["retrieved_at"] = ts
            item["is_verified_live"] = False
            enriched.append(item)

        return {
            "success": True,
            "destination": destination,
            "mode": mode,
            "rooms_needed": rooms,
            "nights": nights,
            "retrieved_at": ts,
            "limitation": self.get_capabilities().limitation_note,
            "hotels": enriched,
        }
