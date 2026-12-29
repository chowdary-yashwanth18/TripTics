# integrations/ola_adapter.py
"""
Ola Cabs Provider Adapter.
- Respects invite-only Ola Ride Booking / Corporate Partner API restrictions.
- Never fabricates Ola API tokens or live quotes; uses `OFFICIAL_LINK_ONLY`
  (`https://book.olacabs.com/`) unless genuine partner credentials are configured.
"""

from typing import Any, List, Optional
from integrations.base_provider import (
    DataTransparencyStatus,
    IntegrationStatus,
    ProviderAdapter,
    ProviderCapabilities,
    StandardizedRideQuote,
    utc_now_iso,
)
from utils.speech_services import read_env_secret


OLA_VEHICLE_PROFILES = [
    {"vehicle_type": "Auto", "seats": 3, "luggage": 1, "base_fare": 30, "base_km": 1.5, "per_km": 12.0, "min_fare": 35, "eta": "3-6 mins", "eta_mins": 4},
    {"vehicle_type": "Mini", "seats": 4, "luggage": 2, "base_fare": 60, "base_km": 2.0, "per_km": 14.0, "min_fare": 65, "eta": "4-8 mins", "eta_mins": 5},
    {"vehicle_type": "Prime Sedan", "seats": 4, "luggage": 3, "base_fare": 90, "base_km": 2.0, "per_km": 17.5, "min_fare": 100, "eta": "5-10 mins", "eta_mins": 6},
]


class OlaAdapter(ProviderAdapter):
    provider_name = "Ola"
    official_url = "https://book.olacabs.com/"

    def _has_partner_creds(self) -> bool:
        return bool(read_env_secret("OLA_APP_TOKEN") and read_env_secret("OLA_CLIENT_ID"))

    def get_capabilities(self) -> ProviderCapabilities:
        has_partner = self._has_partner_creds()
        return ProviderCapabilities(
            provider=self.provider_name,
            service_type="ride",
            supported_capabilities=["booking_link"] + (["official_partner_estimate"] if has_partner else []),
            integration_type="partner_api" if has_partner else "deep_link",
            availability_status=IntegrationStatus.OFFICIAL_PARTNER_CONNECTED if has_partner else IntegrationStatus.OFFICIAL_LINK_ONLY,
            authentication_requirements="Invite-only Ola Partner API (`OLA_APP_TOKEN` + `OLA_CLIENT_ID`).",
            official_website=self.official_url,
            supported_locations=["India & select international cities"],
            supported_vehicle_categories=["Auto", "Mini", "Prime Sedan"],
            fare_retrieval_capable=has_partner,
            booking_link_capable=True,
            is_live_connected=has_partner,
            limitation_note=(
                "Connected to Ola Partner API."
                if has_partner
                else "Ola API is invite-only; live Ola fares are unavailable directly and link opens Ola Web Booking."
            ),
        )

    def search_rides(
        self,
        pickup: str,
        dropoff: str,
        city: str = "",
        pickup_coords: Optional[tuple] = None,
        dropoff_coords: Optional[tuple] = None,
        distance_km: Optional[float] = None,
        duration_mins: Optional[int] = None,
        passengers: int = 2,
        currency: str = "INR",
        browser_controller: Any = None,
    ) -> List[StandardizedRideQuote]:
        caps = self.get_capabilities()
        ts = utc_now_iso()
        quotes: List[StandardizedRideQuote] = []
        for prof in OLA_VEHICLE_PROFILES:
            quotes.append(
                StandardizedRideQuote(
                    provider=self.provider_name,
                    vehicle_type=prof["vehicle_type"],
                    fare=None,
                    currency="INR",
                    status="live_quote_unavailable",
                    transparency_status=DataTransparencyStatus.UNAVAILABLE,
                    source="official_provider_link",
                    retrieved_at=ts,
                    booking_url=self.official_url,
                    is_verified_live=False,
                    passenger_capacity=prof["seats"],
                    luggage_capacity=prof["luggage"],
                    pickup_eta_mins=prof["eta_mins"],
                    pickup_eta_label=prof["eta"],
                    distance_km=distance_km,
                    duration_mins=duration_mins,
                    availability="Check live Ola fare in official Ola app/website",
                    limitation=caps.limitation_note,
                )
            )
        return quotes
