"""
utils/transport_fares.py
Structured City-Specific Local Transport Tariff Database & Fare Calculator.

Responsibilities:
- Loads data/city_transport_fares.json with municipal, RTC, and ride-hailing tariffs.
- Calculates realistic fares using verified road distance, travel duration congestion
  waiting charges, minimum fare floors, night-time surcharges, and counter/airport fees.
- Never fabricates live API quotes; always returns explicit provenance metadata
  (source, last_updated, is_live=False, and exact breakdown components).
"""

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

_TARIFF_DB_CACHE: Optional[Dict[str, Any]] = None

_AIRPORT_KW = (
    "airport", "vtz", "rgia", "kia", "kempegowda", "shamshabad", "gannavaram",
    "vga", "dabolim", "mopa", "goi", "gox", "terminal", "aerodrome", "flight",
)
_RAIL_KW = (
    "railway", "station", "junction", "jn", "terminus", "central", "cantt",
    "vskp", "bza", "ksr", "secunderabad", "nampally", "kacheguda", "madgaon", "thivim",
)


def _db_path() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "city_transport_fares.json")


def load_city_transport_db() -> Dict[str, Any]:
    """Loads structured city transport tariff records from data/city_transport_fares.json."""
    global _TARIFF_DB_CACHE
    if _TARIFF_DB_CACHE is not None:
        return _TARIFF_DB_CACHE
    path = _db_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                _TARIFF_DB_CACHE = json.load(f)
                return _TARIFF_DB_CACHE
        except Exception:
            pass
    _TARIFF_DB_CACHE = {"schema_version": "1.0.0", "last_updated": "2026-12-29", "cities": {}}
    return _TARIFF_DB_CACHE


def resolve_city_tariff_profile(location_str: str, country_key: str = "india") -> Tuple[Optional[Dict[str, Any]], bool]:
    """
    Resolves the matching city tariff profile from data/city_transport_fares.json.
    Returns (profile_dict, is_exact_city_match).
    Returns (None, False) for non-Indian profiles handled by COUNTRY_RIDE_SERVICES.
    """
    if country_key not in ("india", "india_goa", "india_hill_rural"):
        return None, False

    db = load_city_transport_db()
    cities = db.get("cities") or {}
    loc_low = re.sub(r"\s+", " ", str(location_str or "").strip().lower())

    if country_key == "india_goa" and "goa" in cities:
        return cities["goa"], True
    if country_key == "india_hill_rural" and "india_hill_rural" in cities:
        return cities["india_hill_rural"], False

    for ckey, profile in cities.items():
        if ckey in ("india_default", "india_hill_rural"):
            continue
        cname = str(profile.get("city") or "").strip().lower()
        aliases = [str(a).strip().lower() for a in (profile.get("aliases") or [])]
        candidates = [c for c in ([cname, ckey] + aliases) if c]
        for cand in candidates:
            if (cand in loc_low) and re.search(rf"\b{re.escape(cand)}\b", loc_low):
                return profile, True

    return cities.get("india_default"), False


def _has_any_kw(text: str, keywords: Tuple[str, ...]) -> bool:
    low = str(text or "").lower()
    return any((kw in low) and re.search(rf"\b{re.escape(kw)}\b", low) for kw in keywords)


def is_mode_relevant_for_route(
    tariff_item: Dict[str, Any],
    pickup: str = "",
    dropoff: str = "",
    location: str = "",
) -> bool:
    """Shows Airport or Railway transport only when relevant to the route endpoints."""
    scope = str(tariff_item.get("availability_scope") or "always").strip().lower()
    combined = f"{pickup} {dropoff} {location}"
    if scope == "airport":
        return _has_any_kw(combined, _AIRPORT_KW)
    if scope == "railway":
        return _has_any_kw(combined, _RAIL_KW)
    return True


def calculate_mode_fare(
    tariff_item: Dict[str, Any],
    distance_km: Optional[float],
    duration_mins: Optional[int],
    *,
    time_of_day: str = "day",
    units_needed: int = 1,
    has_verified_distance: bool = True,
    currency_rate: float = 1.0,
    currency_code: str = "INR",
    currency_symbol: str = "₹",
    city_label: str = "",
    is_exact_city_tariff: bool = True,
) -> Dict[str, Any]:
    """
    Computes an indicative fare range + itemized cost breakdown for a single transport category.
    Strictly distinguishes verified road distance estimates from unavailable distance states.
    """
    min_fare = float(tariff_item.get("minimum_fare") or tariff_item.get("base_fare") or 0.0)
    base_fare = float(tariff_item.get("base_fare") or min_fare)
    base_km = float(tariff_item.get("base_km") or 1.5)
    per_km = float(tariff_item.get("per_km_fare") or tariff_item.get("per_km") or 0.0)
    wait_per_min = float(tariff_item.get("waiting_charge_per_min") or 0.0)
    night_pct = float(tariff_item.get("night_surcharge_pct") or 0.0)
    add_fee = float(tariff_item.get("additional_fee") or 0.0)
    spread = tariff_item.get("traffic_spread") or [0.93, 1.25]
    low_mult = float(spread[0]) if len(spread) >= 1 else 0.93
    high_mult = float(spread[1]) if len(spread) >= 2 else 1.25
    night_mode = str(time_of_day or "day").strip().lower() == "night"
    units = max(1, int(units_needed or 1))

    tariff_source = str(tariff_item.get("source") or "Regional Benchmark")
    if not is_exact_city_tariff and city_label:
        tariff_source = f"{tariff_source} — Note: exact tariff for {city_label} unavailable"
    last_updated = str(tariff_item.get("last_updated") or "2026-12-01")

    if not has_verified_distance or distance_km is None or float(distance_km) <= 0:
        return {
            "pricing_state": "price_unavailable",
            "is_live": False,
            "pricing_badge": "Price Unavailable",
            "estimated_min_fare": None,
            "estimated_max_fare": None,
            "estimated_total_cost": None,
            "estimated_fare_inr": None,
            "fare_range_inr": None,
            "fare_label": "Distance / Fare Unavailable — verify live price in provider app",
            "fare_breakdown": None,
            "price_source": tariff_source,
            "last_updated": last_updated,
            "night_surcharge_applied": False,
            "night_surcharge_pct": night_pct,
        }

    d_km = max(0.3, float(distance_km))
    d_mins = max(3, int(duration_mins or round(d_km * 2.2 + 4)))

    extra_km = max(0.0, d_km - base_km)
    base_charge = base_fare
    distance_charge = extra_km * per_km

    # Congestion/waiting time above smooth free-flow road speed (~34 km/h + 3 min pickup buffer)
    free_flow_mins = max(4.0, (d_km / 34.0) * 60.0 + 3.0)
    delay_mins = max(0.0, float(d_mins) - free_flow_mins)
    waiting_charge = delay_mins * wait_per_min

    day_subtotal = max(min_fare, base_charge + distance_charge + waiting_charge + add_fee)
    night_charge = (day_subtotal * (night_pct / 100.0)) if (night_mode and night_pct > 0) else 0.0
    unit_total = day_subtotal + night_charge
    total_local = max(min_fare * units, unit_total * units)

    # Practical integer rounding (nearest ₹5 for INR >= 100 so never misleadingly overly-precise!)
    def _round_practical(val: float, floor_val: float = 1.0) -> int:
        if currency_code == "INR" and val >= 100:
            return max(int(math_ceil_or_int(floor_val)), int(round(val / 5.0) * 5))
        return max(1, int(round(val)))

    min_floor_total = min_fare * units * (1.0 + (night_pct / 100.0 if night_mode else 0.0))
    est_min_local = _round_practical(total_local * low_mult, min_floor_total)
    est_total_local = _round_practical(total_local, min_floor_total)
    est_max_local = _round_practical(total_local * high_mult, min_floor_total)
    if est_max_local < est_total_local:
        est_max_local = est_total_local
    if est_min_local > est_total_local:
        est_min_local = est_total_local

    if currency_code == "INR":
        est_min_inr = est_min_local
        est_total_inr = est_total_local
        est_max_inr = est_max_local
        fare_label = f"Estimated: ₹{est_min_inr:,}–₹{est_max_inr:,} (avg ₹{est_total_inr:,})"
    else:
        rate = currency_rate if (currency_rate and currency_rate != 1.0) else 1.0
        est_min_inr = max(30, int(round((est_min_local / rate) / 5.0) * 5))
        est_total_inr = max(30, int(round((est_total_local / rate) / 5.0) * 5))
        est_max_inr = max(est_min_inr, int(round((est_max_local / rate) / 5.0) * 5))
        fare_label = (
            f"Estimated: {currency_symbol}{est_min_local:,}–{currency_symbol}{est_max_local:,} "
            f"(~₹{est_min_inr:,}–₹{est_max_inr:,})"
        )

    return {
        "pricing_state": "estimated_fare",
        "is_live": False,
        "pricing_badge": "Indicative Estimate",
        "estimated_min_fare": est_min_inr,
        "estimated_max_fare": est_max_inr,
        "estimated_total_cost": est_total_inr,
        "estimated_fare_inr": est_total_inr,
        "fare_range_inr": [est_min_inr, est_max_inr],
        "estimated_min_local": est_min_local,
        "estimated_max_local": est_max_local,
        "estimated_total_local": est_total_local,
        "fare_label": fare_label,
        "fare_breakdown": {
            "base_fare": int(round(base_charge * units)),
            "base_km_included": base_km,
            "per_km_rate": per_km,
            "billable_extra_km": round(extra_km, 1),
            "distance_charge": int(round(distance_charge * units)),
            "waiting_charge": int(round(waiting_charge * units)),
            "delay_mins_estimated": round(delay_mins, 1),
            "additional_fee": int(round(add_fee * units)),
            "night_surcharge": int(round(night_charge * units)),
            "night_surcharge_pct": night_pct,
            "minimum_fare": int(round(min_fare * units)),
        },
        "price_source": tariff_source,
        "last_updated": last_updated,
        "night_surcharge_applied": bool(night_mode and night_pct > 0),
        "night_surcharge_pct": night_pct,
    }


def math_ceil_or_int(val: float) -> int:
    try:
        return max(1, int(round(float(val))))
    except Exception:
        return 1
