# services/live_ride_service.py
"""
Autonomous Ride Search Coordinator Service.
Follows exact priority hierarchy:
1. Official provider API
2. Officially supported partner integration
3. Permitted browser automation (without bypassing security/anti-bot)
4. Official provider booking / deep link
5. Clearly labelled estimated route or fare alternative (kept separate!)
"""

from typing import Any, Dict, List, Optional, Tuple
from automation.browser_controller import BrowserAutomationController
from integrations import build_default_provider_registry
from integrations.base_provider import DataTransparencyStatus, IntegrationStatus, utc_now_iso
from integrations.location_service import LocationService
from services.comparison_service import RideComparisonEngine
from utils.agents.tool_registry import compute_cab_comparison


class RideSearchService:
    """Orchestrates location resolution -> provider adapters -> honest comparison."""

    def __init__(self, registry=None, browser_controller=None):
        self.registry = registry or build_default_provider_registry()
        self.browser_controller = browser_controller

    def search_and_compare(
        self,
        pickup: str,
        dropoff: str,
        city: str = "",
        passengers: int = 2,
        luggage: int = 1,
        providers: Optional[List[str]] = None,
        vehicle_type: str = "",
        sort_by: str = "lowest_fare",
        pickup_coords: Optional[Tuple[float, float]] = None,
        dropoff_coords: Optional[Tuple[float, float]] = None,
        allow_browser: bool = False,
    ) -> Dict[str, Any]:
        # Step 1: Location resolution & route distance/time
        route = LocationService.calculate_route(
            pickup=pickup,
            dropoff=dropoff,
            city=city,
            pickup_coords=pickup_coords,
            dropoff_coords=dropoff_coords,
        )
        p_meta = route.get("pickup_meta") or {}
        d_meta = route.get("dropoff_meta") or {}
        p_coords = (p_meta["lat"], p_meta["lon"]) if (p_meta and "lat" in p_meta) else pickup_coords
        d_coords = (d_meta["lat"], d_meta["lon"]) if (d_meta and "lat" in d_meta) else dropoff_coords

        browser_ctrl = None
        created_browser = False
        if allow_browser and BrowserAutomationController.is_runtime_available():
            browser_ctrl = self.browser_controller or BrowserAutomationController()
            created_browser = self.browser_controller is None

        raw_quotes: List[Dict[str, Any]] = []
        provider_checks: List[Dict[str, Any]] = []
        allowed = {str(p).strip().lower() for p in (providers or []) if str(p).strip()}

        try:
            for adapter in self.registry.list_adapters(service_type="ride"):
                if allowed and adapter.provider_name.lower() not in allowed:
                    continue
                caps = adapter.get_capabilities()
                try:
                    quotes = adapter.search_rides(
                        pickup=pickup,
                        dropoff=dropoff,
                        city=city,
                        pickup_coords=p_coords,
                        dropoff_coords=d_coords,
                        distance_km=route.get("distance_km"),
                        duration_mins=route.get("duration_mins"),
                        passengers=passengers,
                        browser_controller=browser_ctrl,
                    )
                    for q in quotes:
                        raw_quotes.append(q.to_dict())
                    provider_checks.append({
                        "provider": adapter.provider_name,
                        "integration_status": caps.availability_status.value,
                        "is_live_connected": caps.is_live_connected,
                        "official_website": caps.official_website,
                        "limitation": caps.limitation_note,
                        "checked_ok": True,
                    })
                except Exception as exc:
                    provider_checks.append({
                        "provider": adapter.provider_name,
                        "integration_status": IntegrationStatus.TEMPORARILY_UNAVAILABLE.value,
                        "is_live_connected": False,
                        "official_website": caps.official_website,
                        "limitation": f"Provider check error: {exc}",
                        "checked_ok": False,
                    })
        finally:
            if created_browser and browser_ctrl is not None:
                browser_ctrl.close()

        # Step 2: Separate route-based estimates using existing TripTics fare engine
        legacy_comp = compute_cab_comparison(
            destination=city or dropoff,
            pickup=pickup,
            dropoff=dropoff,
            passengers=passengers,
            luggage=luggage,
            vehicle_type=vehicle_type,
            sort_by="pickup_time" if sort_by in ("fastest_pickup", "pickup_time") else (
                "capacity" if sort_by in ("capacity", "preferred_vehicle") else "lowest_price"
            ),
            providers=providers,
        )
        est_alts = []
        ts_now = utc_now_iso()
        for opt in (legacy_comp.get("options") or []):
            est_item = dict(opt)
            est_item["transparency_status"] = (
                DataTransparencyStatus.ESTIMATED.value
                if opt.get("pricing_state") == "estimated_fare"
                else DataTransparencyStatus.UNAVAILABLE.value
            )
            est_item["source"] = "TripTics Distance & Regional Tariff Estimator"
            est_item["retrieved_at"] = ts_now
            est_item["currency"] = "INR"
            est_item["is_verified_live"] = False
            est_alts.append(est_item)

        compared = RideComparisonEngine.compare(
            live_quotes=raw_quotes,
            estimated_alternatives=est_alts,
            passengers=passengers,
            luggage=luggage,
            preferred_vehicle=vehicle_type,
            sort_by=sort_by,
            providers_filter=providers,
            distance_km=legacy_comp.get("distance_km") or route.get("distance_km"),
            duration_mins=legacy_comp.get("duration_mins") or route.get("duration_mins"),
            distance_verified=bool(legacy_comp.get("distance_verified") or route.get("distance_verified")),
            route_source=legacy_comp.get("route_source") or route.get("route_source") or "unverified",
            pickup=pickup,
            dropoff=dropoff,
            destination=city or legacy_comp.get("destination") or "",
            google_maps_url=legacy_comp.get("google_maps_url"),
        )
        compared["provider_registry"] = provider_checks
        compared["legacy_comparison"] = legacy_comp
        return compared
