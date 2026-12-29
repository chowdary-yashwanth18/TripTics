# services/comparison_service.py
"""
Provider-Independent Real-Time Ride Price Comparison Engine.
Rules enforced strictly:
1. Never compare an estimated price as if it were a confirmed live fare.
2. Only declare an outright 'Cheapest Verified Option' when >= 2 comparable
   LIVE_VERIFIED provider quotes exist; if only 1 verified quote exists, explicitly
   report 'Cheapest among the providers successfully checked'.
3. Keep verified options, providers not successfully checked, and estimated
   alternatives separated cleanly.
4. Respect passenger & luggage capacity constraints strictly.
"""

import math
import re
from typing import Any, Dict, List, Optional

from integrations.base_provider import DataTransparencyStatus, utc_now_iso


class RideComparisonEngine:
    """Evaluates verified quotes separately from route-calculated estimates."""

    @staticmethod
    def compare(
        live_quotes: List[Dict[str, Any]],
        estimated_alternatives: Optional[List[Dict[str, Any]]] = None,
        passengers: int = 2,
        luggage: int = 1,
        preferred_vehicle: str = "",
        sort_by: str = "lowest_fare",
        providers_filter: Optional[List[str]] = None,
        distance_km: Optional[float] = None,
        duration_mins: Optional[int] = None,
        distance_verified: bool = False,
        route_source: str = "unverified",
        pickup: str = "",
        dropoff: str = "",
        destination: str = "",
        google_maps_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        pax = max(1, min(100, int(passengers or 2)))
        lug = max(0, min(50, int(luggage or 0)))
        allowed = {str(p).strip().lower() for p in (providers_filter or []) if str(p).strip()}
        pref_v = str(preferred_vehicle or "").strip().lower()

        verified_options: List[Dict[str, Any]] = []
        unavailable_providers: List[Dict[str, Any]] = []
        excluded_reasons: List[str] = []

        def _capacity_ok(item: Dict[str, Any]) -> bool:
            prov = str(item.get("provider") or "")
            vtype = str(item.get("vehicle_type") or item.get("vehicle_raw") or "")
            cap = int(item.get("passenger_capacity") or 4)
            lug_cap = int(item.get("luggage_capacity") or 1)
            if allowed and prov.lower() not in allowed:
                return False
            if pref_v and pref_v not in vtype.lower():
                return False
            if pax > cap and cap < 3:
                excluded_reasons.append(f"{prov} {vtype} excluded ({cap}-seat cannot carry {pax} passengers)")
                return False
            if pax == 4 and cap < 4:
                excluded_reasons.append(f"{prov} {vtype} excluded ({cap}-seat cannot carry 4 passengers)")
                return False
            if lug > 0 and lug_cap == 0:
                excluded_reasons.append(f"{prov} {vtype} excluded (0 luggage capacity)")
                return False
            return True

        seen_unavail = set()
        for q in (live_quotes or []):
            if not _capacity_ok(q):
                continue
            is_live = bool(q.get("is_verified_live") and q.get("fare") is not None)
            if is_live:
                enriched = dict(q)
                enriched["pricing_state"] = "live_quote"
                enriched["transparency_status"] = DataTransparencyStatus.LIVE_VERIFIED.value
                enriched["pricing_badge"] = "Verified Live Fare"
                verified_options.append(enriched)
            else:
                key = (q.get("provider"), q.get("vehicle_type"))
                if key not in seen_unavail:
                    seen_unavail.add(key)
                    u = dict(q)
                    u["pricing_state"] = "price_unavailable"
                    u["transparency_status"] = DataTransparencyStatus.UNAVAILABLE.value
                    u["pricing_badge"] = "Live Quote Unavailable"
                    unavailable_providers.append(u)

        # Sort verified options according to requested criterion
        def _sort_key(item: Dict[str, Any]):
            fare = float(item.get("fare")) if item.get("fare") is not None else 999999.0
            eta = int(item.get("pickup_eta_mins") or 99)
            dur = int(item.get("duration_mins") or duration_mins or 999)
            cap = int(item.get("passenger_capacity") or 4)
            if sort_by in ("fastest_pickup", "pickup_time"):
                return (eta, fare, dur)
            if sort_by == "shortest_journey":
                return (dur, fare, eta)
            if sort_by in ("capacity", "preferred_vehicle"):
                return (-cap, fare, eta)
            return (fare, eta, dur)

        verified_options.sort(key=_sort_key)

        # Honest cheapest verified announcement rule
        verified_providers_count = len({o.get("provider", "").lower() for o in verified_options})
        cheapest_verified = verified_options[0] if verified_options else None
        if len(verified_options) >= 2 and verified_providers_count >= 2:
            recommendation_label = f"Lowest Verified Fare: {cheapest_verified['provider']} {cheapest_verified['vehicle_type']}"
            verdict_scope = "comparable_multi_provider"
        elif len(verified_options) == 1 or verified_providers_count == 1:
            recommendation_label = (
                f"Cheapest among the providers successfully checked: "
                f"{cheapest_verified['provider']} {cheapest_verified['vehicle_type']}"
            )
            verdict_scope = "single_verified_provider"
        else:
            recommendation_label = "No Live Verified Fare Available — See Official Links & Separate Estimates"
            verdict_scope = "estimates_and_links_only"

        if cheapest_verified is not None:
            cheapest_verified["is_recommended"] = True
            cheapest_verified["recommendation_badge"] = (
                "Cheapest Verified" if verdict_scope == "comparable_multi_provider" else "Lowest Checked Quote"
            )

        # Estimated alternatives kept STRICTLY SEPARATE from verified_options
        filtered_estimates: List[Dict[str, Any]] = []
        for est in (estimated_alternatives or []):
            prov = str(est.get("provider") or "")
            if allowed and prov.lower() not in allowed:
                continue
            if pref_v and pref_v not in str(est.get("vehicle_type") or est.get("vehicle_category") or "").lower():
                continue
            filtered_estimates.append(est)

        return {
            "destination": destination,
            "pickup": pickup,
            "dropoff": dropoff,
            "passengers": pax,
            "luggage": lug,
            "sort_by": sort_by,
            "distance_km": distance_km,
            "duration_mins": duration_mins,
            "distance_verified": distance_verified,
            "route_source": route_source,
            "google_maps_url": google_maps_url,
            "retrieved_at": utc_now_iso(),
            "recommendation_label": recommendation_label,
            "verdict_scope": verdict_scope,
            "cheapest_verified_option": cheapest_verified,
            "verified_options": verified_options,
            "unavailable_providers": unavailable_providers,
            "estimated_alternatives": filtered_estimates,
            "excluded_reasons": list(dict.fromkeys(excluded_reasons)),
        }
