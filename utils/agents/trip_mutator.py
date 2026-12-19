# ============================================================
# utils/agents/trip_mutator.py  -  Dynamic Trip Mutations & Verifier
# ============================================================
"""
Executes stateful mutations on active trip plans using genuine TripTics engines:
- Replace expensive hotel with verified lower-cost options under nightly cap
- Add activity themes (adventure, heritage, temples, dining, beaches) to day slots
- Extend/shorten trip duration or compare alternative durations (e.g. 3 vs 4 days)
- Remove or switch destinations cleanly
- Reorganize itinerary days based on live/seasonal weather conditions
- Verify post-execution state invariants before confirming completion
"""

from datetime import date, timedelta
import math
from utils.data_loader import load_destinations
from utils.destination_guide import get_destination_master_guide
from utils.hotel_generator import generate_hotels
from utils.places_api import get_tourist_attractions
from utils.recommender import recommend_destinations
from utils.trip_tracker import create_or_update_trip, get_all_trips, get_trip_details
from utils.weather_service import get_weather_forecast


def replace_expensive_hotel(active_plan, destination, days, travelers, budget):
    """Finds a lower-cost verified stay under the revised nightly budget cap."""
    nights = max(1, int(days) - 1)
    rooms = math.ceil(max(1, int(travelers)) / 2.0)
    nightly_cap = max(800, int((int(budget) * 0.38) / (nights * rooms)))

    stays = generate_hotels(destination)
    if not stays:
        return {
            "success": False,
            "verified": False,
            "message": f"No verified stays are listed in TripTics for {destination}. I will not fabricate availability.",
            "stays": [],
            "nightly_cap": nightly_cap,
        }

    current_names = {
        str(s.get("name", "")).strip().lower()
        for s in (active_plan or {}).get("recommended_stays", [])
        if s.get("name")
    }
    sorted_all = sorted(stays, key=lambda s: (float(s.get("price") or 99999), -float(s.get("rating") or 0)))
    within_cap = [s for s in sorted_all if float(s.get("price") or 0) <= nightly_cap]

    # Prefer a verified stay that was not the previously shown expensive option if one exists
    cheaper_new = [s for s in (within_cap or sorted_all) if str(s.get("name", "")).strip().lower() not in current_names]
    picks = (cheaper_new or within_cap or sorted_all)[:3]
    best = picks[0]
    best_price = int(float(best.get("price") or 0))
    verified_under_cap = best_price <= nightly_cap

    return {
        "success": True,
        "verified": verified_under_cap,
        "stays": picks,
        "selected_stay": best,
        "nightly_cap": nightly_cap,
        "rooms": rooms,
        "message": (
            f"Selected **{best.get('name')}** at an estimated **₹{best_price:,}/night** "
            f"(within your ₹{nightly_cap:,}/night target for {rooms} room{'s' if rooms > 1 else ''})."
            if verified_under_cap
            else f"Lowest listed estimate in {destination} is **{best.get('name')}** at **₹{best_price:,}/night**, "
                 f"slightly above your ₹{nightly_cap:,}/night cap. All rates shown are reference estimates."
        ),
    }


def add_activities_to_itinerary(active_plan, destination, style_key, days):
    """Pulls real spots for the requested theme (adventure/temple/beach/heritage/dining) and enriches itinerary."""
    guide = get_destination_master_guide(destination, "", days=max(1, int(days)))
    spots = guide.get("tourist_spots", {})

    cat_map = {
        "adventure": ("hills_viewpoints", "waterfalls", "beaches_lakes", "parks_botanical", "fun_zones_waterparks"),
        "nature": ("hills_viewpoints", "waterfalls", "parks_botanical", "beaches_lakes", "zoo_wildlife"),
        "temple": ("temples", "heritage_monuments"),
        "heritage": ("heritage_monuments", "temples", "shopping_malls"),
        "beach": ("beaches_lakes", "hills_viewpoints"),
        "dining": ("shopping_malls", "parks_botanical"),
    }
    target_cats = cat_map.get(style_key, ("hills_viewpoints", "heritage_monuments", "temples"))

    candidates = []
    for cat in target_cats:
        for item in spots.get(cat, []) or []:
            nm = item.get("name") if isinstance(item, dict) else str(item)
            if nm and nm not in candidates:
                candidates.append(nm)

    if len(candidates) < 2:
        try:
            api_spots, _ = get_tourist_attractions(destination, limit=6)
            for item in api_spots or []:
                nm = item.get("name")
                if nm and nm not in candidates:
                    candidates.append(nm)
        except Exception:
            pass

    existing_days = list((active_plan or {}).get("itinerary_days") or [])
    if not existing_days:
        raw_itin = guide.get("enthusiastic_itinerary", [])
        existing_days = [
            {
                "day_number": d.get("day_number"),
                "highlights": [s.get("title") for s in d.get("slots", [])[:3] if s.get("title")],
            }
            for d in raw_itin[: int(days)]
        ]

    added = []
    existing_flat = {h.lower() for d in existing_days for h in d.get("highlights", [])}
    for cand in candidates:
        if cand.lower() not in existing_flat and len(added) < 2:
            added.append(cand)
            existing_flat.add(cand.lower())

    if added and existing_days:
        target_day = existing_days[-1]
        target_day.setdefault("highlights", []).extend(added)
    elif added:
        existing_days = [{"day_number": 1, "highlights": added}]

    return {
        "success": bool(candidates),
        "added_spots": added,
        "all_candidates": candidates[:5],
        "itinerary_days": existing_days,
    }


def reorganize_itinerary_for_weather(active_plan, destination, days):
    """Checks forecast and orders indoor activities ahead of outdoor spots if rain/storms appear."""
    try:
        weather = get_weather_forecast(destination)
    except Exception:
        weather = {"condition": "Clear", "temp_max": "--", "temp_min": "--"}

    cond_low = str(weather.get("condition", "")).lower()
    is_rainy = any(w in cond_low for w in ("rain", "storm", "thunder", "drizzle", "shower"))

    guide = get_destination_master_guide(destination, "", days=max(1, int(days)))
    spots = guide.get("tourist_spots", {})

    indoor = []
    for cat in ("temples", "heritage_monuments", "shopping_malls"):
        for item in spots.get(cat, []) or []:
            nm = item.get("name") if isinstance(item, dict) else str(item)
            if nm and nm not in indoor:
                indoor.append(nm)

    outdoor = []
    for cat in ("beaches_lakes", "hills_viewpoints", "waterfalls", "parks_botanical"):
        for item in spots.get(cat, []) or []:
            nm = item.get("name") if isinstance(item, dict) else str(item)
            if nm and nm not in outdoor:
                outdoor.append(nm)

    itin = list((active_plan or {}).get("itinerary_days") or [])
    if not itin:
        raw_itin = guide.get("enthusiastic_itinerary", [])
        itin = [
            {
                "day_number": d.get("day_number"),
                "highlights": [s.get("title") for s in d.get("slots", [])[:3] if s.get("title")],
            }
            for d in raw_itin[: int(days)]
        ]

    if is_rainy and indoor:
        # Prioritize indoor protected spots on Day 1 and shift outdoor stops to later clearer slots
        if itin:
            itin[0]["highlights"] = indoor[:3]
        if len(itin) > 1 and outdoor:
            itin[1]["highlights"] = outdoor[:3]

    return {
        "success": True,
        "weather": weather,
        "is_rainy": is_rainy,
        "indoor_spots": indoor[:4],
        "outdoor_spots": outdoor[:4],
        "itinerary_days": itin,
    }


def save_plan_to_diary_verified(starting_city, destination, days, travelers, budget):
    """Persists active plan into Trip Diary and verifies read-back."""
    all_trips = get_all_trips()
    match = next((t for t in all_trips if t.get("destination", "").lower() == destination.lower()), None)
    if match:
        trip_id = match["id"]
    else:
        start_d = date.today().isoformat()
        end_d = (date.today() + timedelta(days=max(1, int(days)))).isoformat()
        trip_id = create_or_update_trip(
            destination,
            start_d,
            end_d,
            origin=starting_city,
            travelers=int(travelers),
            notes=f"Created by TripTics Voice Concierge ({days} days, budget ₹{int(budget):,})",
        )
    details = get_trip_details(trip_id)
    verified = bool(details and details.get("id") == trip_id)
    return {
        "success": verified,
        "verified": verified,
        "trip_id": trip_id,
        "details": details,
    }
