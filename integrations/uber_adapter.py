# integrations/uber_adapter.py
"""
Uber Ride Provider Adapter.
- Checks for an authorized Uber API token (`UBER_SERVER_TOKEN` / `UBER_OAUTH_TOKEN`)
  and follows official terms (never scrapes restricted pages or performs prohibited comparisons).
- Without authorized Uber API credentials, remains `OFFICIAL_LINK_ONLY` and generates a
  valid official `https://m.uber.com/ul/` pickup/dropoff deep link.
"""

import json
import urllib.parse
import urllib.request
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


UBER_VEHICLE_PROFILES = [
    {"vehicle_type": "Auto", "seats": 3, "luggage": 1, "base_fare": 32, "base_km": 1.5, "per_km": 12.0, "min_fare": 35, "eta": "3-6 mins", "eta_mins": 4},
    {"vehicle_type": "Go", "seats": 4, "luggage": 2, "base_fare": 60, "base_km": 2.0, "per_km": 14.5, "min_fare": 70, "eta": "4-8 mins", "eta_mins": 5},
    {"vehicle_type": "XL", "seats": 6, "luggage": 4, "base_fare": 140, "base_km": 2.0, "per_km": 23.0, "min_fare": 150, "eta": "6-12 mins", "eta_mins": 7},
]


class UberAdapter(ProviderAdapter):
    provider_name = "Uber"
    official_url = "https://m.uber.com/ul/?action=setPickup"

    def _get_token(self) -> str:
        return read_env_secret("UBER_OAUTH_TOKEN") or read_env_secret("UBER_SERVER_TOKEN")

    def build_deep_link(
        self,
        pickup: str,
        dropoff: str,
        city: str = "",
        pickup_coords: Optional[tuple] = None,
        dropoff_coords: Optional[tuple] = None,
    ) -> str:
        params = {"action": "setPickup", "client_id": read_env_secret("UBER_CLIENT_ID", "triptics") or "triptics"}
        if pickup_coords and len(pickup_coords) == 2:
            params["pickup[latitude]"] = f"{pickup_coords[0]:.6f}"
            params["pickup[longitude]"] = f"{pickup_coords[1]:.6f}"
            params["pickup[nickname]"] = pickup or "Pickup"
        elif pickup and not pickup.lower().startswith("current location"):
            pk = f"{pickup}, {city}" if city and city.lower() not in pickup.lower() else pickup
            params["pickup[formatted_address]"] = pk
        else:
            params["pickup"] = "my_location"

        if dropoff_coords and len(dropoff_coords) == 2:
            params["dropoff[latitude]"] = f"{dropoff_coords[0]:.6f}"
            params["dropoff[longitude]"] = f"{dropoff_coords[1]:.6f}"
            params["dropoff[nickname]"] = dropoff or "Destination"
        elif dropoff:
            dp = f"{dropoff}, {city}" if city and city.lower() not in dropoff.lower() else dropoff
            params["dropoff[formatted_address]"] = dp

        return "https://m.uber.com/ul/?" + urllib.parse.urlencode(params)

    def get_capabilities(self) -> ProviderCapabilities:
        token = self._get_token()
        allow_live = read_env_secret("UBER_ALLOW_PRICE_API", "0") == "1"
        has_live = bool(token and allow_live)
        return ProviderCapabilities(
            provider=self.provider_name,
            service_type="ride",
            supported_capabilities=["deep_link", "pickup_dropoff_prefill"] + (["official_estimate_api"] if has_live else []),
            integration_type="official_api" if has_live else "deep_link",
            availability_status=IntegrationStatus.LIVE_API_CONNECTED if has_live else IntegrationStatus.OFFICIAL_LINK_ONLY,
            authentication_requirements="Requires approved Uber Developer OAuth / Rides API access & UBER_ALLOW_PRICE_API=1 per Uber API terms.",
            official_website="https://www.uber.com/",
            supported_locations=["Global & Indian metro/tier-2 cities"],
            supported_vehicle_categories=["Auto", "Go", "XL"],
            fare_retrieval_capable=has_live,
            booking_link_capable=True,
            is_live_connected=has_live,
            limitation_note=(
                "Connected to authorized Uber API."
                if has_live
                else "Uber developer price API requires explicit partner approval; TripTics provides official pre-filled Uber deep links + separate estimates."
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
        deep_url = self.build_deep_link(pickup, dropoff, city, pickup_coords, dropoff_coords)
        ts = utc_now_iso()

        # Priority 1: Official Uber API ONLY when token + explicit permission + coordinates exist
        token = self._get_token()
        if caps.is_live_connected and token and pickup_coords and dropoff_coords:
            try:
                api_url = (
                    "https://api.uber.com/v1.2/estimates/price?"
                    + urllib.parse.urlencode({
                        "start_latitude": pickup_coords[0],
                        "start_longitude": pickup_coords[1],
                        "end_latitude": dropoff_coords[0],
                        "end_longitude": dropoff_coords[1],
                    })
                )
                req = urllib.request.Request(
                    api_url,
                    headers={"Authorization": f"Bearer {token}", "Accept-Language": "en_US"},
                )
                payload = json.loads(urllib.request.urlopen(req, timeout=4.0).read().decode("utf-8"))
                prices = payload.get("prices") or []
                if prices:
                    live_out = []
                    for p in prices:
                        low_est = p.get("low_estimate")
                        high_est = p.get("high_estimate")
                        fare_val = float(low_est) if low_est is not None else None
                        dname = str(p.get("display_name") or "Uber").strip()
                        seats = 6 if "xl" in dname.lower() else (3 if "auto" in dname.lower() else 4)
                        live_out.append(
                            StandardizedRideQuote(
                                provider=self.provider_name,
                                vehicle_type=dname,
                                fare=fare_val,
                                currency=str(p.get("currency_code") or "INR"),
                                status="live_quote",
                                transparency_status=DataTransparencyStatus.LIVE_VERIFIED,
                                source="uber_official_api",
                                retrieved_at=ts,
                                booking_url=deep_url,
                                is_verified_live=True,
                                passenger_capacity=seats,
                                luggage_capacity=4 if seats >= 6 else (1 if seats <= 3 else 2),
                                pickup_eta_mins=None,
                                distance_km=round(float(p.get("distance") or 0) * 1.60934, 1) if p.get("distance") else distance_km,
                                duration_mins=max(1, int(round(float(p.get("duration") or 0) / 60.0))) if p.get("duration") else duration_mins,
                                availability="Official Uber API price range retrieved",
                                fare_range=[int(low_est), int(high_est)] if (low_est is not None and high_est is not None) else None,
                            )
                        )
                    return live_out
            except Exception:
                # Fall through cleanly to unavailable live quote state without faking success
                pass

        quotes: List[StandardizedRideQuote] = []
        for prof in UBER_VEHICLE_PROFILES:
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
                    booking_url=deep_url,
                    is_verified_live=False,
                    passenger_capacity=prof["seats"],
                    luggage_capacity=prof["luggage"],
                    pickup_eta_mins=prof["eta_mins"],
                    pickup_eta_label=prof["eta"],
                    distance_km=distance_km,
                    duration_mins=duration_mins,
                    availability="Open pre-filled Uber deep link to view live upfront fare",
                    limitation=caps.limitation_note,
                )
            )
        return quotes
