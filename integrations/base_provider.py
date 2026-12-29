# integrations/base_provider.py
"""
Centralized Provider Integration Registry & Standardized Adapter Contracts.
Guarantees strict distinction between:
- Registered provider vs. genuinely connected provider API
- Verified live fare vs. route estimate vs. unavailable price
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional


class IntegrationStatus(str, Enum):
    LIVE_API_CONNECTED = "LIVE_API_CONNECTED"
    OFFICIAL_PARTNER_CONNECTED = "OFFICIAL_PARTNER_CONNECTED"
    PERMITTED_BROWSER_AUTOMATION = "PERMITTED_BROWSER_AUTOMATION"
    OFFICIAL_LINK_ONLY = "OFFICIAL_LINK_ONLY"
    TEMPORARILY_UNAVAILABLE = "TEMPORARILY_UNAVAILABLE"
    NOT_SUPPORTED = "NOT_SUPPORTED"


class DataTransparencyStatus(str, Enum):
    LIVE_VERIFIED = "LIVE_VERIFIED"
    ESTIMATED = "ESTIMATED"
    FALLBACK = "FALLBACK"
    UNAVAILABLE = "UNAVAILABLE"
    USER_PROVIDED = "USER_PROVIDED"


def utc_now_iso() -> str:
    """Returns UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ProviderCapabilities:
    """Describes what a provider actually supports and requires."""
    provider: str
    service_type: str  # ride | hotel
    supported_capabilities: List[str]
    integration_type: str  # official_api | partner_api | permitted_browser | deep_link
    availability_status: IntegrationStatus
    authentication_requirements: str
    official_website: str
    supported_locations: List[str]
    supported_vehicle_categories: List[str]
    fare_retrieval_capable: bool = False
    booking_link_capable: bool = True
    is_live_connected: bool = False
    limitation_note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["availability_status"] = self.availability_status.value
        return d


@dataclass
class StandardizedRideQuote:
    """Standardized ride result object enforced across all ride adapters."""
    provider: str
    vehicle_type: str
    fare: Optional[float]
    currency: str = "INR"
    status: str = "live_quote_unavailable"
    transparency_status: DataTransparencyStatus = DataTransparencyStatus.UNAVAILABLE
    source: str = "official_provider_link"
    retrieved_at: Optional[str] = None
    booking_url: str = ""
    is_verified_live: bool = False
    passenger_capacity: int = 4
    luggage_capacity: int = 2
    pickup_eta_mins: Optional[int] = None
    pickup_eta_label: str = "Varies by nearby drivers"
    distance_km: Optional[float] = None
    duration_mins: Optional[int] = None
    availability: str = "Check live availability in official provider app"
    additional_charges_note: Optional[str] = None
    limitation: str = ""
    fare_range: Optional[List[int]] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["transparency_status"] = self.transparency_status.value
        return d


class ProviderAdapter:
    """Base interface for all TripTics travel provider adapters."""

    provider_name: str = "BaseProvider"

    def get_capabilities(self) -> ProviderCapabilities:
        raise NotImplementedError

    def is_available_live(self) -> bool:
        caps = self.get_capabilities()
        return bool(caps.is_live_connected and caps.availability_status in (
            IntegrationStatus.LIVE_API_CONNECTED,
            IntegrationStatus.OFFICIAL_PARTNER_CONNECTED,
        ))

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
        return []


class ProviderRegistry:
    """Centralized registry tracking providers, integration states, and live health."""

    def __init__(self):
        self._adapters: Dict[str, ProviderAdapter] = {}

    def register(self, adapter: ProviderAdapter) -> None:
        key = adapter.provider_name.strip().lower()
        self._adapters[key] = adapter

    def get(self, provider_name: str) -> Optional[ProviderAdapter]:
        return self._adapters.get(str(provider_name or "").strip().lower())

    def list_adapters(self, service_type: Optional[str] = None) -> List[ProviderAdapter]:
        out = []
        for ad in self._adapters.values():
            caps = ad.get_capabilities()
            if service_type and caps.service_type != service_type:
                continue
            out.append(ad)
        return out

    def describe_all(self, service_type: Optional[str] = None) -> List[Dict[str, Any]]:
        return [ad.get_capabilities().to_dict() for ad in self.list_adapters(service_type=service_type)]
