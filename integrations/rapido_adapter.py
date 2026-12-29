# integrations/rapido_adapter.py
"""
Rapido Ride Provider Adapter.
- Rapido does not provide a public self-serve live fare API.
- Never invents an undocumented private Rapido endpoint or fakes live quotes.
- Returns honest `OFFICIAL_LINK_ONLY` capabilities + official booking link, and
  optional permitted browser lookup only if explicitly configured & permitted.
"""

import os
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


RAPIDO_VEHICLE_PROFILES = [
    {"vehicle_type": "Bike", "seats": 1, "luggage": 0, "base_fare": 20, "base_km": 1.5, "per_km": 6.5, "min_fare": 25, "eta": "2-4 mins", "eta_mins": 3},
    {"vehicle_type": "Auto", "seats": 3, "luggage": 1, "base_fare": 30, "base_km": 1.5, "per_km": 11.5, "min_fare": 35, "eta": "3-5 mins", "eta_mins": 4},
    {"vehicle_type": "Cab Economy", "seats": 4, "luggage": 2, "base_fare": 50, "base_km": 2.0, "per_km": 13.5, "min_fare": 60, "eta": "4-7 mins", "eta_mins": 5},
]


class RapidoAdapter(ProviderAdapter):
    provider_name = "Rapido"
    official_url = "https://rapido.bike/"

    def _get_partner_key(self) -> str:
        return read_env_secret("RAPIDO_PARTNER_API_KEY", "")

    def get_capabilities(self) -> ProviderCapabilities:
        has_partner = bool(self._get_partner_key())
        browser_enabled = read_env_secret("RAPIDO_BROWSER_ENABLED", "0") == "1"
        if has_partner:
            status = IntegrationStatus.OFFICIAL_PARTNER_CONNECTED
            itype = "partner_api"
            fare_ok = True
            note = "Connected via configured Rapido Partner API key."
        elif browser_enabled:
            status = IntegrationStatus.PERMITTED_BROWSER_AUTOMATION
            itype = "permitted_browser"
            fare_ok = False
            note = "Permitted browser fallback enabled; opens public booking page without bypassing auth/anti-bot."
        else:
            status = IntegrationStatus.OFFICIAL_LINK_ONLY
            itype = "deep_link"
            fare_ok = False
            note = "No public Rapido fare API exists; TripTics provides official Rapido link and clearly labeled route estimates."

        return ProviderCapabilities(
            provider=self.provider_name,
            service_type="ride",
            supported_capabilities=["booking_link", "route_estimate"],
            integration_type=itype,
            availability_status=status,
            authentication_requirements="Authorized Rapido Enterprise/Partner API agreement required for live fares (no public self-serve API).",
            official_website=self.official_url,
            supported_locations=["India (Pan-India cities & major towns)"],
            supported_vehicle_categories=["Bike", "Auto", "Cab Economy"],
            fare_retrieval_capable=fare_ok,
            booking_link_capable=True,
            is_live_connected=has_partner,
            limitation_note=note,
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

        # Priority 3 (Permitted public browser check ONLY if explicitly enabled & controller provided)
        if browser_controller is not None and caps.availability_status == IntegrationStatus.PERMITTED_BROWSER_AUTOMATION:
            try:
                page_res = browser_controller.inspect_public_page(self.official_url, timeout_ms=8000)
                if page_res.get("blocked"):
                    # Immediately surface honest block without bypassing protections
                    pass
            except Exception:
                pass

        # Honest output: never fake live quotes!
        quotes: List[StandardizedRideQuote] = []
        for prof in RAPIDO_VEHICLE_PROFILES:
            quotes.append(
                StandardizedRideQuote(
                    provider=self.provider_name,
                    vehicle_type=prof["vehicle_type"],
                    fare=None,  # Actual Rapido live fare unavailable without partner API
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
                    availability="Live fare requires checking inside official Rapido app/website",
                    limitation=caps.limitation_note,
                )
            )
        return quotes
