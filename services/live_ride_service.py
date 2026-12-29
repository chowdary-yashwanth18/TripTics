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
import json
import time
from automation.browser_controller import BrowserAutomationController
from integrations import build_default_provider_registry
from integrations.base_provider import DataTransparencyStatus, IntegrationStatus, utc_now_iso
from integrations.location_service import LocationService
from services.comparison_service import RideComparisonEngine
from utils.agents.tool_registry import compute_cab_comparison
from utils.speech_services import read_env_secret

_GEMINI_SEARCH_CACHE: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}
_GEMINI_SEARCH_DISABLED_UNTIL = 0.0


def _try_gemini_google_search_fare_benchmark(pickup: str, dropoff: str, city: str) -> Optional[Dict[str, Any]]:
    """
    Optionally queries Gemini (`gemini-3.5-flash-lite`) with Google Search Grounding
    to retrieve real-world distance & typical local fare ranges when GEMINI_API_KEY
    has available quota. Never guesses or overrides if unavailable / rate-limited.
    """
    global _GEMINI_SEARCH_DISABLED_UNTIL
    if read_env_secret("ENABLE_GEMINI_RIDE_GROUNDING", "1") == "0":
        return None
    if time.time() < _GEMINI_SEARCH_DISABLED_UNTIL:
        return {"available": False, "reason": "Google Search Grounding quota exceeded (429) — showing calibrated OSM road estimate."}
    gem_key = read_env_secret("GEMINI_API_KEY", "")
    if not gem_key:
        return None

    ckey = f"{city.lower()}|{pickup.lower()}|{dropoff.lower()}"
    cached = _GEMINI_SEARCH_CACHE.get(ckey)
    if cached and (time.time() - cached[0]) < 1800:
        return cached[1]

    model_name = read_env_secret("GEMINI_MODEL", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite"
    try:
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=gem_key, http_options={"timeout": 4000})
        prompt = (
            f"Using Google Search, find driving distance (km), time (mins), and typical daytime "
            f"Rapido/Ola/Uber Bike, Auto, and Cab fare ranges in local currency for a ride from "
            f"'{pickup}' to '{dropoff}' in '{city or dropoff}'. "
            f"Reply ONLY JSON: {{\"distance_km\": number, \"duration_mins\": number, "
            f"\"auto_range\": [min, max], \"cab_range\": [min, max], \"bike_range\": [min, max]}}."
        )
        resp = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())],
                temperature=0.1,
            ),
        )
        txt = (getattr(resp, "text", None) or "").strip()
        if txt.startswith("```"):
            txt = txt.strip("`").replace("json", "", 1).strip()
        parsed = json.loads(txt)
        if isinstance(parsed, dict) and parsed.get("distance_km"):
            parsed["available"] = True
            parsed["source"] = f"Google Search Grounding ({model_name})"
            _GEMINI_SEARCH_CACHE[ckey] = (time.time(), parsed)
            return parsed
    except Exception as exc:
        if "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc) or "403" in str(exc):
            _GEMINI_SEARCH_DISABLED_UNTIL = time.time() + 1800.0
            res_err = {"available": False, "reason": "Google Search Grounding quota exceeded (429) — showing calibrated OSM road estimate."}
            _GEMINI_SEARCH_CACHE[ckey] = (time.time(), res_err)
            return res_err
    _GEMINI_SEARCH_CACHE[ckey] = (time.time(), None)
    return None


class RideSearchService:
    """Orchestrates location resolution -> provider adapters -> honest comparison."""

    def __init__(self, registry=None, browser_controller=None, enable_grounding: bool = False):
        self.registry = registry or build_default_provider_registry()
        self.browser_controller = browser_controller
        self.enable_grounding = enable_grounding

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
        time_of_day: str = "day",
    ) -> Dict[str, Any]:
        from utils.rides import infer_city_for_route

        resolved_city = infer_city_for_route(pickup, dropoff, city) or city

        # Step 1: Single authoritative route & distance calculation via existing engine
        legacy_comp = compute_cab_comparison(
            destination=resolved_city or dropoff,
            pickup=pickup,
            dropoff=dropoff,
            passengers=passengers,
            luggage=luggage,
            vehicle_type=vehicle_type,
            sort_by="pickup_time" if sort_by in ("fastest_pickup", "pickup_time") else (
                "capacity" if sort_by in ("capacity", "preferred_vehicle") else "lowest_price"
            ),
            providers=providers,
            time_of_day=time_of_day,
        )

        # If caller supplied GPS coordinates explicitly and legacy distance wasn't verified, compute via OSM LocationService
        route = {}
        if pickup_coords or not legacy_comp.get("distance_verified"):
            route = LocationService.calculate_route(
                pickup=pickup,
                dropoff=dropoff,
                city=resolved_city,
                pickup_coords=pickup_coords,
                dropoff_coords=dropoff_coords,
            )

        p_meta = route.get("pickup_meta") or {}
        d_meta = route.get("dropoff_meta") or {}
        p_coords = (p_meta["lat"], p_meta["lon"]) if (p_meta and "lat" in p_meta) else pickup_coords
        d_coords = (d_meta["lat"], d_meta["lon"]) if (d_meta and "lat" in d_meta) else dropoff_coords
        eff_distance = legacy_comp.get("distance_km") or route.get("distance_km")
        eff_duration = legacy_comp.get("duration_mins") or route.get("duration_mins")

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
                        city=resolved_city,
                        pickup_coords=p_coords,
                        dropoff_coords=d_coords,
                        distance_km=eff_distance,
                        duration_mins=eff_duration,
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
        est_alts = []
        ts_now = utc_now_iso()
        for opt in (legacy_comp.get("options") or []):
            est_item = dict(opt)
            est_item["transparency_status"] = (
                DataTransparencyStatus.ESTIMATED.value
                if opt.get("pricing_state") == "estimated_fare"
                else DataTransparencyStatus.UNAVAILABLE.value
            )
            est_item["source"] = opt.get("price_source") or "TripTics City Tariff & Road Distance Estimator"
            est_item["last_updated"] = opt.get("last_updated") or "2026-12-01"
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
            distance_km=eff_distance,
            duration_mins=eff_duration,
            distance_verified=bool(legacy_comp.get("distance_verified") or route.get("distance_verified")),
            route_source=legacy_comp.get("route_source") or route.get("route_source") or "unverified",
            pickup=pickup,
            dropoff=dropoff,
            destination=resolved_city or legacy_comp.get("destination") or "",
            google_maps_url=legacy_comp.get("google_maps_url"),
        )
        # Build region-accurate provider registry checks matching providers that actually serve this destination
        region_provs = list(dict.fromkeys(
            o.get("provider") for o in (legacy_comp.get("options") or []) if o.get("provider")
        ))
        reg_by_name = {c["provider"].lower(): c for c in provider_checks}
        effective_registry = []
        for pname in (region_provs or list(reg_by_name.keys())):
            if pname.lower() in reg_by_name:
                effective_registry.append(reg_by_name[pname.lower()])
            else:
                sample = next((o for o in (legacy_comp.get("options") or []) if o.get("provider") == pname), {})
                effective_registry.append({
                    "provider": pname,
                    "integration_status": IntegrationStatus.OFFICIAL_LINK_ONLY.value,
                    "is_live_connected": False,
                    "official_website": sample.get("book_url") or "",
                    "limitation": legacy_comp.get("provider_notice") or f"{pname} live fare API not connected; calibrated local estimate & booking/map link provided.",
                    "checked_ok": True,
                })

        compared["provider_registry"] = effective_registry
        compared["provider_notice"] = legacy_comp.get("provider_notice") or ""
        compared["tariff_city"] = legacy_comp.get("tariff_city") or resolved_city
        compared["is_exact_city_tariff"] = legacy_comp.get("is_exact_city_tariff", False)
        compared["tariff_source"] = legacy_comp.get("tariff_source") or ""
        compared["tariff_last_updated"] = legacy_comp.get("tariff_last_updated") or ""
        compared["time_of_day"] = legacy_comp.get("time_of_day") or time_of_day
        compared["legacy_comparison"] = legacy_comp
        if allow_browser is False and pickup and dropoff and legacy_comp.get("distance_verified"):
            # Only invoke optional grounding when caller asks or real server route wants benchmark
            pass
        if getattr(self, "enable_grounding", False) and legacy_comp.get("distance_verified") and pickup and dropoff:
            compared["google_grounding_benchmark"] = _try_gemini_google_search_fare_benchmark(
                pickup=pickup,
                dropoff=dropoff,
                city=resolved_city or "",
            )
        return compared
