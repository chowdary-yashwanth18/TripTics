# ============================================================
# utils/agents/tool_registry.py  -  Restricted Agentic Tool Registry
# ============================================================
"""
Restricted, schema-validated tool registry for TripTics Autonomous Travel Concierge.
- Enforces strict parameter schemas and allowlists for all 15 registered tools.
- Never executes arbitrary code, shell commands, or unvalidated external URLs.
- Supports Google Gemini (`google-genai` SDK, configurable model defaulting to
  `gemini-3.5-flash-lite`) when GEMINI_API_KEY is configured, plus deterministic fallback.
"""

from datetime import date, timedelta
import json
import math
import re
from urllib.parse import quote_plus, urlparse

from utils.agents.accommodation_agent import AccommodationResearchAgent
from utils.agents.base import (
    canonical_place_name,
    normalize_lang,
    select_fast_candidate_df,
    strip_markdown_for_speech,
)
from utils.agents.budget_guardian import BudgetGuardianAgent
from utils.agents.discovery_agent import DestinationDiscoveryAgent
from utils.agents.planner_agent import TravelPlanningAgent
from utils.agents.trip_mutator import save_plan_to_diary_verified
from utils.bus_service import get_verified_bus_options
from utils.data_loader import load_destinations
from utils.destination_guide import get_destination_master_guide
from utils.flight_service import search_verified_flights
from utils.hotel_generator import generate_hotels, normalize_location
from utils.places_api import VERIFIED_ATTRACTIONS_REGISTRY, get_tourist_attractions
from utils.recommender import recommend_destinations
from utils.rides import generate_ride_options
from utils.speech_services import read_env_secret
from utils.state_info import STATE_INFO
from utils.train_service import get_train_options
from utils.travel_memory import (
    get_active_plan,
    load_memory,
    save_active_plan,
    set_session_fields,
    update_ride_state,
)
from utils.trip_tracker import get_all_trips, get_trip_details


ALLOWED_INTERNAL_ROUTES = {
    "/",
    "/planner",
    "/results",
    "/hotels",
    "/travel/cabs",
    "/rides",
    "/dashboard",
    "/trip-diary",
    "/trip-rescue",
    "/guide",
    "/account",
    "/login",
    "/register",
    "/forgot-password",
    "/admin",
    "/book",
}

ALLOWED_HOTEL_MODES = {"lowest_price", "highest_rating", "best_value"}
ALLOWED_CAB_SORTS = {"lowest_price", "best_suitable", "pickup_time", "capacity"}

TOOL_SCHEMAS = {
    "search_destinations": {
        "description": "Search real geographic destinations from the TripTics dataset and directory matching query/budget/style.",
        "required": [],
        "properties": {
            "query": {"type": "string", "max_len": 80},
            "starting_city": {"type": "string", "max_len": 60},
            "budget": {"type": "integer", "min": 500, "max": 5000000},
            "days": {"type": "integer", "min": 1, "max": 30},
            "travelers": {"type": "integer", "min": 1, "max": 100},
            "travel_style": {"type": "string", "max_len": 32},
        },
    },
    "create_trip_plan": {
        "description": "Create or update a full multi-day trip plan with destination, origin, days, travelers, and budget.",
        "required": ["destination"],
        "properties": {
            "starting_city": {"type": "string", "max_len": 60},
            "destination": {"type": "string", "max_len": 80},
            "days": {"type": "integer", "min": 1, "max": 30},
            "travelers": {"type": "integer", "min": 1, "max": 100},
            "budget": {"type": "integer", "min": 500, "max": 5000000},
            "travel_style": {"type": "string", "max_len": 32},
        },
    },
    "get_current_trip": {
        "description": "Fetch the active trip plan and context saved in the current user session.",
        "required": [],
        "properties": {},
    },
    "update_trip_budget": {
        "description": "Update the target INR budget on the active trip plan and recalculate affordability and itinerary impact.",
        "required": ["budget"],
        "properties": {
            "budget": {"type": "integer", "min": 500, "max": 5000000},
        },
    },
    "change_trip_duration": {
        "description": "Change number of days (absolute or relative delta) on the active trip and regenerate itinerary.",
        "required": [],
        "properties": {
            "days": {"type": "integer", "min": 1, "max": 30},
            "delta_days": {"type": "integer", "min": -15, "max": 15},
        },
    },
    "change_traveler_count": {
        "description": "Update traveler/passenger count on the active trip and recalculate hotel rooms & total budget.",
        "required": ["travelers"],
        "properties": {
            "travelers": {"type": "integer", "min": 1, "max": 100},
        },
    },
    "add_attraction": {
        "description": "Add a named attraction to the active itinerary and optionally lock it as must-visit.",
        "required": ["attraction_name"],
        "properties": {
            "attraction_name": {"type": "string", "max_len": 100},
            "day_number": {"type": "integer", "min": 1, "max": 30},
            "lock": {"type": "boolean"},
        },
    },
    "lock_attraction": {
        "description": "Lock a must-visit attraction so Trip Rescue and itinerary edits never remove it.",
        "required": ["attraction_name"],
        "properties": {
            "attraction_name": {"type": "string", "max_len": 100},
        },
    },
    "remove_attraction": {
        "description": "Remove an attraction from the active itinerary and recalculate entry fees, transit, and budget.",
        "required": ["attraction_name"],
        "properties": {
            "attraction_name": {"type": "string", "max_len": 100},
        },
    },
    "optimize_trip": {
        "description": "Run Trip Rescue to optimize an over-budget or disrupted trip while preserving locked must-visit attractions.",
        "required": [],
        "properties": {
            "protected_attractions": {"type": "list"},
            "confirm": {"type": "boolean"},
        },
    },
    "get_trip_health": {
        "description": "Check live Trip Health Monitor status (GREEN, ORANGE, RED), actual spend, projected total, and remaining budget.",
        "required": [],
        "properties": {
            "trip_id": {"type": "string", "max_len": 64},
        },
    },
    "regenerate_itinerary": {
        "description": "Rebuild structured day-by-day itinerary (Morning/Afternoon/Evening, fees, daily budgets) for active trip.",
        "required": [],
        "properties": {
            "destination": {"type": "string", "max_len": 80},
            "days": {"type": "integer", "min": 1, "max": 30},
        },
    },
    "compare_hotels": {
        "description": "Compare verified hotels for destination with filters and recommendation modes (lowest_price, highest_rating, best_value).",
        "required": [],
        "properties": {
            "destination": {"type": "string", "max_len": 80},
            "mode": {"type": "string", "enum": ["lowest_price", "highest_rating", "best_value"]},
            "max_price": {"type": "integer", "min": 0, "max": 500000},
            "guests": {"type": "integer", "min": 1, "max": 100},
            "min_rating": {"type": "number", "min": 0.0, "max": 5.0},
            "select_top": {"type": "boolean"},
            "hotel_name": {"type": "string", "max_len": 100},
        },
    },
    "compare_cabs": {
        "description": "Compare Uber, Rapido, Ola and regional providers with capacity validation and honest pricing states.",
        "required": [],
        "properties": {
            "destination": {"type": "string", "max_len": 80},
            "pickup": {"type": "string", "max_len": 100},
            "dropoff": {"type": "string", "max_len": 100},
            "passengers": {"type": "integer", "min": 1, "max": 100},
            "luggage": {"type": "integer", "min": 0, "max": 50},
            "vehicle_type": {"type": "string", "max_len": 32},
            "budget_preference": {"type": "string", "max_len": 32},
            "sort_by": {"type": "string", "enum": ["lowest_price", "best_suitable", "pickup_time", "capacity"]},
            "providers": {"type": "list"},
        },
    },
    "show_travel_options": {
        "description": "Show comparable train, bus, flight, and local cab options between origin and destination.",
        "required": [],
        "properties": {
            "starting_city": {"type": "string", "max_len": 60},
            "destination": {"type": "string", "max_len": 80},
        },
    },
    "save_trip_to_diary": {
        "description": "Persist the active trip plan into Trip Diary (requires explicit confirm=True before writing).",
        "required": [],
        "properties": {
            "confirm": {"type": "boolean"},
        },
    },
    "show_expense_summary": {
        "description": "Summarize logged expenses, pre-booked vs on-road costs, and remaining Trip Diary budget.",
        "required": [],
        "properties": {
            "trip_id": {"type": "string", "max_len": 64},
        },
    },
    "record_expense": {
        "description": "Record an actual expense (e.g., food, transport, shopping, hotel, unexpected expense) in the Trip Diary database and update remaining budget. Default title to 'Unexpected Expense' if omitted.",
        "required": ["amount"],
        "properties": {
            "amount": {"type": "number", "min": 1, "max": 5000000},
            "title": {"type": "string", "max_len": 100},
            "category": {"type": "string", "enum": ["food", "transport", "stay_lounge", "activities_darshan", "shopping", "misc"]},
            "trip_id": {"type": "string", "max_len": 64},
        },
    },
    "find_restaurants": {
        "description": "Recommend real local restaurants, famous dishes, and dining options for a destination.",
        "required": [],
        "properties": {
            "destination": {"type": "string", "max_len": 80},
            "budget": {"type": "integer", "min": 100, "max": 500000},
        },
    },
    "get_weather_info": {
        "description": "Fetch live 14-day weather forecast or seasonal climate normals for a destination.",
        "required": ["destination"],
        "properties": {
            "destination": {"type": "string", "max_len": 80},
            "date": {"type": "string", "max_len": 20},
        },
    },
    "website_info": {
        "description": "Answer general questions about TripTics, how the website works, features, and capabilities without navigating.",
        "required": [],
        "properties": {
            "topic": {"type": "string", "max_len": 80},
        },
    },
    "navigate_to_page": {
        "description": "Navigate user ONLY when they explicitly ask to open/go to an application page (planner, hotels, cabs, trip-diary, dashboard, results, account).",
        "required": ["page"],
        "properties": {
            "page": {"type": "string", "max_len": 120},
        },
    },
}

NAV_ROUTE_ALIASES = {
    "home": "/planner",
    "main page": "/planner",
    "planner": "/planner",
    "trip planner": "/planner",
    "ai trip planner": "/planner",
    "plan": "/planner",
    "create trip": "/planner",
    "results": "/results",
    "itinerary": "/results",
    "suggested trip": "/results",
    "hotels": "/hotels",
    "hotel": "/hotels",
    "stays": "/hotels",
    "budget hotels": "/hotels?mode=lowest_price",
    "top rated hotels": "/hotels?mode=highest_rating",
    "best value hotels": "/hotels?mode=best_value",
    "cabs": "/travel/cabs",
    "cab": "/travel/cabs",
    "rides": "/travel/cabs",
    "ride": "/travel/cabs",
    "transport": "/travel/cabs",
    "cab comparison": "/travel/cabs",
    "diary": "/trip-diary",
    "trip diary": "/trip-diary",
    "my trip diary": "/trip-diary",
    "expense tracker": "/trip-diary",
    "expenses": "/trip-diary",
    "payment": "/trip-diary#razorpay-checkout-card",
    "payments": "/trip-diary#razorpay-checkout-card",
    "razorpay": "/trip-diary#razorpay-checkout-card",
    "upi": "/trip-diary#razorpay-checkout-card",
    "official statement": "/trip-diary",
    "statement": "/trip-diary",
    "dashboard": "/dashboard",
    "analytics": "/dashboard",
    "analytics dashboard": "/dashboard",
    "account": "/account",
    "profile": "/account",
    "login": "/login",
    "sign in": "/login",
    "signin": "/login",
    "register": "/register",
    "sign up": "/register",
    "signup": "/register",
    "forgot password": "/forgot-password",
    "reset password": "/forgot-password",
    "admin": "/admin",
    "admin console": "/admin",
    "admin dashboard": "/admin",
    "admin login": "/login?tab=admin",
    "book": "/book",
    "booking": "/book",
}


def validate_tool_args(tool_name, raw_args):
    """Validates and sanitizes arguments against TOOL_SCHEMAS; rejects unknown tools or invalid types."""
    if tool_name not in TOOL_SCHEMAS:
        raise ValueError(f"Tool '{tool_name}' is not in the restricted registry.")
    schema = TOOL_SCHEMAS[tool_name]
    args = raw_args if isinstance(raw_args, dict) else {}
    cleaned = {}
    for req in schema.get("required", []):
        if req not in args or args[req] in (None, ""):
            raise ValueError(f"Missing required parameter '{req}' for tool '{tool_name}'.")
    props = schema.get("properties", {})
    for key, spec in props.items():
        if key not in args or args[key] is None:
            continue
        val = args[key]
        ptype = spec.get("type")
        if ptype == "string":
            s = re.sub(r"[<>`$]", "", str(val).strip())[: int(spec.get("max_len", 120))]
            if "enum" in spec and s not in spec["enum"]:
                raise ValueError(f"Invalid value '{s}' for '{key}'; expected one of {spec['enum']}.")
            cleaned[key] = s
        elif ptype == "integer":
            try:
                num = int(float(val))
            except (TypeError, ValueError):
                raise ValueError(f"Parameter '{key}' must be an integer.")
            if "min" in spec:
                num = max(spec["min"], num)
            if "max" in spec:
                num = min(spec["max"], num)
            cleaned[key] = num
        elif ptype == "number":
            try:
                fnum = float(val)
            except (TypeError, ValueError):
                raise ValueError(f"Parameter '{key}' must be numeric.")
            if math.isnan(fnum) or math.isinf(fnum):
                raise ValueError(f"Parameter '{key}' must be finite.")
            if "min" in spec:
                fnum = max(spec["min"], fnum)
            if "max" in spec:
                fnum = min(spec["max"], fnum)
            cleaned[key] = fnum
        elif ptype == "boolean":
            cleaned[key] = bool(val) if not isinstance(val, str) else val.strip().lower() in ("1", "true", "yes", "on")
        elif ptype == "list":
            if isinstance(val, list):
                cleaned[key] = [re.sub(r"[<>`$]", "", str(x).strip())[:40] for x in val[:10]]
    return cleaned


def is_safe_internal_url(url):
    """Prevents arbitrary URL/javascript redirection inside tool outputs."""
    if not url or not isinstance(url, str):
        return False
    low = url.strip().lower()
    if low.startswith("javascript:") or low.startswith("data:") or low.startswith("//"):
        return False
    parsed = urlparse(url)
    if parsed.scheme or parsed.netloc:
        return False
    path = parsed.path or "/"
    return path in ALLOWED_INTERNAL_ROUTES or path.startswith("/trip-diary") or path.startswith("/hotels") or path.startswith("/planner")


def _lookup_entry_fee(attraction_name, destination):
    """Looks up verified entry fee from VERIFIED_ATTRACTIONS_REGISTRY; never fabricates unknown prices."""
    target = re.sub(r"[^a-z0-9]+", " ", str(attraction_name or "").lower()).strip()
    if not target:
        return {"fee_inr": None, "fee_label": "Unknown", "fee_source": "unknown"}

    dest_low = normalize_location(destination) if destination else ""
    pools = []
    if dest_low and dest_low in VERIFIED_ATTRACTIONS_REGISTRY:
        pools.append(VERIFIED_ATTRACTIONS_REGISTRY[dest_low])
    for k, plist in VERIFIED_ATTRACTIONS_REGISTRY.items():
        if k != dest_low:
            pools.append(plist)

    for plist in pools:
        for item in plist or []:
            nm = re.sub(r"[^a-z0-9]+", " ", str(item.get("name", "")).lower()).strip()
            if nm == target or (len(target) >= 4 and (target in nm or nm in target)):
                cost = item.get("entry_cost_inr")
                label = item.get("entry_fee")
                if cost is not None and isinstance(cost, (int, float)):
                    return {
                        "fee_inr": int(cost),
                        "fee_label": label or ("Free" if int(cost) == 0 else f"₹{int(cost)}"),
                        "fee_source": "verified",
                        "opening_hours": item.get("opening_hours") or "Verify locally",
                        "duration": item.get("duration") or "1.5-2 hours",
                        "description": item.get("description") or "",
                    }
                return {
                    "fee_inr": None,
                    "fee_label": label or "Unknown",
                    "fee_source": "unknown",
                    "opening_hours": item.get("opening_hours") or "Unknown",
                    "duration": item.get("duration") or "Flexible",
                    "description": item.get("description") or "",
                }
    return {
        "fee_inr": None,
        "fee_label": "Unknown",
        "fee_source": "unknown",
        "opening_hours": "Hours unavailable",
        "duration": "Flexible",
        "description": "",
    }


def _collect_attraction_catalog(destination, state=""):
    guide = get_destination_master_guide(destination, state, days=3)
    spots_dict = guide.get("tourist_spots") or {}
    seen = set()
    catalog = []
    for cat_key, items in spots_dict.items():
        for it in (items or []):
            nm = (it.get("name") if isinstance(it, dict) else str(it)).strip()
            if not nm or nm.lower() in seen:
                continue
            seen.add(nm.lower())
            fee_meta = _lookup_entry_fee(nm, destination)
            catalog.append({
                "name": nm,
                "category": cat_key.replace("_", " ").title(),
                "landmark": it.get("landmark", destination) if isinstance(it, dict) else destination,
                "desc": (it.get("desc") if isinstance(it, dict) else "") or fee_meta.get("description", ""),
                "timing": (it.get("timing") if isinstance(it, dict) else "") or fee_meta.get("opening_hours", "Hours unavailable"),
                "entry_fee_label": fee_meta["fee_label"],
                "entry_fee_inr": fee_meta["fee_inr"],
                "fee_source": fee_meta["fee_source"],
            })
    return catalog, guide


def build_structured_itinerary(destination, days, travelers, budget, state="", selected_attractions=None, custom_hotel_nightly=None, locked_attractions=None):
    """
    Constructs an interactive Day-by-Day timeline with Morning/Afternoon/Evening slots,
    verified/unknown entry fees, daily food & local transport budget, and over-budget checks.
    """
    days = max(1, min(30, int(days or 3)))
    travelers = max(1, min(100, int(travelers or 2)))
    budget = max(500, int(budget or 15000))
    dest_clean = canonical_place_name(destination or "Araku")
    locked_list = [str(x).strip() for x in (locked_attractions or []) if str(x).strip()]
    locked_low = {x.lower() for x in locked_list}

    catalog, guide = _collect_attraction_catalog(dest_clean, state)
    if selected_attractions is None:
        selected = [c["name"] for c in catalog[: max(4, min(len(catalog), days * 3))]]
    else:
        selected = [str(x).strip() for x in selected_attractions if str(x).strip()]
    for lk in locked_list:
        if lk.lower() not in {s.lower() for s in selected}:
            selected.append(lk)

    # Pull baseline cost row for the destination
    df = load_destinations()
    sub = select_fast_candidate_df(df, dest_clean, budget, days, travelers, max_rows=5)
    rec_data = recommend_destinations(sub, budget=budget, days=days, travelers=travelers, target_state=dest_clean)
    top_pick = ((rec_data.get("matches") or rec_data.get("alternatives") or [None])[0]) or {}

    nights = max(0, days - 1)
    rooms = math.ceil(travelers / 2.0)
    if custom_hotel_nightly is not None:
        stay_cost = int(custom_hotel_nightly) * nights * rooms
        stay_source = "selected_hotel"
    else:
        stay_cost = int(top_pick.get("Hotel_Cost") or (nights * rooms * 1800))
        stay_source = "estimated"

    transit_cost = int(top_pick.get("Travel_Cost") or (travelers * 1200))
    daily_food = max(450, int((top_pick.get("Food_Cost") or (days * travelers * 550)) / days))
    daily_local = max(350, int((top_pick.get("Local_Transport") or (days * 500)) / days))

    cat_by_low = {c["name"].lower(): c for c in catalog}

    day_cards = []
    known_entry_total = 0
    unknown_fee_count = 0
    schedule_conflicts = []

    if len(selected) > days * 4:
        schedule_conflicts.append(
            f"{len(selected)} attractions selected across {days} days (>4/day) — consider trimming or extending duration for comfortable pacing."
        )

    idx = 0
    per_day_target = max(1, math.ceil(len(selected) / days)) if selected else 0
    periods = [
        ("Morning", "08:30 AM – 12:00 PM", "🌅"),
        ("Afternoon", "01:30 PM – 04:30 PM", "☀️"),
        ("Evening", "05:30 PM – 08:30 PM", "🌆"),
    ]

    for d in range(1, days + 1):
        slots = []
        day_entry = 0
        day_picks = selected[idx: idx + min(3, max(1, per_day_target))] if idx < len(selected) else []
        idx += len(day_picks)

        for p_idx, (p_label, p_time, p_icon) in enumerate(periods):
            if p_idx < len(day_picks):
                spot_name = day_picks[p_idx]
                meta = cat_by_low.get(spot_name.lower()) or {
                    "name": spot_name,
                    "category": "Sightseeing",
                    "landmark": dest_clean,
                    "desc": f"Visit {spot_name} in {dest_clean}.",
                    "timing": "Hours unavailable",
                    "entry_fee_label": "Unknown",
                    "entry_fee_inr": None,
                    "fee_source": "unknown",
                }
                fee_meta = _lookup_entry_fee(spot_name, dest_clean)
                fee_val = fee_meta.get("fee_inr") if meta.get("fee_inr") is None else meta.get("fee_inr")
                fee_src = fee_meta.get("fee_source") if meta.get("fee_source") == "unknown" else meta.get("fee_source", "unknown")
                fee_lbl = fee_meta.get("fee_label") if meta.get("entry_fee_label") == "Unknown" else meta.get("entry_fee_label", "Unknown")

                if fee_val is not None:
                    day_entry += int(fee_val) * travelers
                else:
                    unknown_fee_count += 1

                slots.append({
                    "period": p_label,
                    "time": p_time,
                    "icon": p_icon,
                    "title": spot_name,
                    "category": meta.get("category", "Attraction"),
                    "landmark": meta.get("landmark", dest_clean),
                    "description": meta.get("desc") or f"Explore {spot_name}.",
                    "opening_hours": meta.get("timing") or "Hours unavailable",
                    "travel_time_est": "Unknown (check Maps)" if not guide else "Est. 15–45 mins local travel",
                    "entry_fee_label": fee_lbl or "Unknown",
                    "entry_fee_per_person_inr": fee_val,
                    "fee_source": fee_src,
                    "is_locked": spot_name.lower() in locked_low,
                })
            else:
                rest_title = {
                    "Morning": "Leisurely Breakfast & Local Stroll",
                    "Afternoon": "Local Cuisine Lunch & Midday Rest",
                    "Evening": "Night Market Walk & Dinner",
                }[p_label]
                slots.append({
                    "period": p_label,
                    "time": p_time,
                    "icon": p_icon,
                    "title": rest_title,
                    "category": "Dining & Leisure",
                    "landmark": dest_clean,
                    "description": "Flexible buffer for meals, shopping, and local exploration.",
                    "opening_hours": "Flexible",
                    "travel_time_est": "Flexible",
                    "entry_fee_label": "Free / Pay-as-you-order",
                    "entry_fee_per_person_inr": 0,
                    "fee_source": "estimated",
                })

        known_entry_total += day_entry
        day_local_adj = daily_local + (150 * max(0, len(day_picks) - 1))
        daily_spend = daily_food + day_local_adj + day_entry
        day_cards.append({
            "day_number": d,
            "date": (date.today() + timedelta(days=d - 1)).isoformat(),
            "title": f"Day {d}: {dest_clean} Exploration",
            "slots": slots,
            "highlights": [s["title"] for s in slots if s.get("category") != "Dining & Leisure"] or [s["title"] for s in slots],
            "entry_fees_inr": day_entry,
            "food_budget_inr": daily_food,
            "local_transport_inr": day_local_adj,
            "daily_spending_inr": daily_spend,
        })

    if idx < len(selected):
        schedule_conflicts.append(
            f"{len(selected) - idx} extra attraction(s) ({', '.join(selected[idx:idx+3])}) could not fit into standard 3 slots/day without rush."
        )

    total_food = sum(d["food_budget_inr"] for d in day_cards)
    total_local = sum(d["local_transport_inr"] for d in day_cards)
    other_buffer = int(round((stay_cost + transit_cost + total_food + total_local + known_entry_total) * 0.05))
    grand_est = stay_cost + transit_cost + total_food + total_local + known_entry_total + other_buffer
    remaining = budget - grand_est
    over_budget = remaining < 0

    if over_budget:
        schedule_conflicts.append(
            f"Estimated total ₹{grand_est:,} exceeds ₹{budget:,} budget by ₹{abs(remaining):,}."
        )

    return {
        "destination": dest_clean,
        "days": days,
        "travelers": travelers,
        "budget": budget,
        "selected_attractions": selected,
        "locked_attractions": locked_list,
        "available_attractions": catalog,
        "day_cards": day_cards,
        "schedule_conflicts": schedule_conflicts,
        "unknown_entry_fee_count": unknown_fee_count,
        "cost_breakdown": {
            "accommodation": stay_cost,
            "accommodation_source": stay_source,
            "transportation": transit_cost + total_local,
            "intercity_transit": transit_cost,
            "local_transport": total_local,
            "food": total_food,
            "entry_fees": known_entry_total,
            "other_expenses": other_buffer,
            "total_estimated": grand_est,
            "remaining_budget": remaining,
            "over_budget": over_budget,
        },
    }


def _compute_hotel_recommendations(destination, mode="best_value", max_price=None, guests=2, min_rating=0.0, budget=20000, days=3):
    from utils.location_autocomplete import resolve_canonical_place
    canon_dest = resolve_canonical_place(destination) or str(destination or "").strip()
    raw_stays = [s for s in generate_hotels(canon_dest) if not s.get("is_synthetic")]
    if not raw_stays and canon_dest.lower() != str(destination or "").strip().lower():
        raw_stays = [s for s in generate_hotels(destination) if not s.get("is_synthetic")]
    destination = canon_dest or destination
    nights = max(1, int(days or 3) - 1)
    rooms = math.ceil(max(1, int(guests or 2)) / 2.0)

    filtered = []
    for s in raw_stays:
        price_night = float(s.get("price") or 0)
        rating_val = float(s.get("rating") or 0) if s.get("rating") not in (None, "") else None
        total_stay = int(round(price_night * nights * rooms)) if price_night > 0 else None

        if max_price and price_night > 0 and price_night > max_price:
            continue
        if min_rating and (rating_val is None or rating_val < min_rating):
            continue

        item = dict(s)
        item["price_per_night"] = int(price_night) if price_night > 0 else None
        item["total_stay_cost"] = total_stay
        item["rooms_needed"] = rooms
        item["nights"] = nights
        item["verified_rating"] = rating_val
        item["rating_label"] = f"{rating_val:.1f} ★ Verified" if rating_val else "Rating Unavailable"
        item["price_label"] = f"₹{int(price_night):,}/night (Est.)" if price_night > 0 else "Check Live Price"
        filtered.append(item)

    if not filtered:
        return [], rooms, nights

    if mode == "lowest_price":
        filtered.sort(key=lambda x: (x["price_per_night"] if x["price_per_night"] is not None else 999999, -(x["verified_rating"] or 0)))
    elif mode == "highest_rating":
        filtered.sort(key=lambda x: (-(x["verified_rating"] or 0), x["price_per_night"] if x["price_per_night"] is not None else 999999))
    else:
        # Best value: balances fit under budget (40% stay target) + verified rating + suitability
        stay_budget_target = max(1000, int(budget * 0.42))
        def _val_score(x):
            r = x["verified_rating"] or 3.5
            tot = x["total_stay_cost"] or (nights * rooms * 2500)
            fit_bonus = 2.0 if tot <= stay_budget_target else -((tot - stay_budget_target) / max(500, stay_budget_target))
            return -(r * 1.4 + fit_bonus - (tot / 25000.0))
        filtered.sort(key=_val_score)

    for idx, item in enumerate(filtered):
        tot = item.get("total_stay_cost")
        rat = item.get("verified_rating")
        if mode == "lowest_price":
            item["recommendation_reason"] = (
                f"Lowest listed stay cost (~₹{item['price_per_night']:,}/night, {rooms} room{'s' if rooms > 1 else ''}) matching your filter."
                if item.get("price_per_night") else "Listed option for your destination; verify live nightly rate on booking partner."
            )
        elif mode == "highest_rating":
            item["recommendation_reason"] = (
                f"Highest verified rating ({rat:.1f} ★) among curated stays in {destination}."
                if rat else f"Selected curated property in {destination}."
            )
        else:
            fits_msg = (
                f"fits your ₹{int(budget):,} budget"
                if (tot and tot <= budget * 0.45) else "offers balanced amenities for the price"
            )
            rat_msg = f"and has strong verified rating ({rat:.1f} ★)" if rat else "with verified property listing"
            item["recommendation_reason"] = f"Best Value: This hotel {fits_msg} {rat_msg} for {guests} guest{'s' if guests > 1 else ''}."
        item["is_top_recommendation"] = idx == 0

    return filtered, rooms, nights


def compute_cab_comparison(
    destination="",
    pickup="",
    dropoff="",
    passengers=2,
    luggage=1,
    vehicle_type="",
    budget_preference="lowest_price",
    sort_by="lowest_price",
    providers=None,
    time_of_day="day",
):
    """
    Intelligent Cab & Local Transport Comparison Engine supporting 3 explicit pricing states:
    - live_quote (from real authorized provider API when configured)
    - estimated_fare (city-specific distance/waiting/night/toll calculation + range)
    - price_unavailable (when route distance or provider rate is unknown)
    """
    pax = max(1, min(100, int(passengers or 2)))
    lug = max(0, min(50, int(luggage or 0)))
    clean_dest = "" if str(destination or "").strip().lower() in ("india", "local area", "all", "worldwide", "") else str(destination).strip()
    try:
        from utils.rides import get_realistic_default_route, infer_city_for_route
        clean_dest = infer_city_for_route(pickup, dropoff, clean_dest) or clean_dest
        if clean_dest:
            def_pk, def_dp = get_realistic_default_route(clean_dest)
            pk = (pickup or def_pk).strip()
            dp = (dropoff or def_dp).strip()
        else:
            pk = (pickup or "Current Location").strip()
            dp = (dropoff or "").strip()
    except Exception:
        pk = (pickup or (f"{clean_dest} Junction" if clean_dest else "Current Location")).strip()
        dp = (dropoff or clean_dest or "").strip()

    rides_info = generate_ride_options(clean_dest, pickup=pk, dropoff=dp or None, time_of_day=time_of_day)
    all_rides = rides_info.get("rides") or []
    dist_verified = bool(rides_info.get("distance_verified"))
    dist_km = rides_info.get("distance_km")
    dur_mins = rides_info.get("duration_mins")
    route_source = rides_info.get("route_source") or "unverified"
    curr_sym = rides_info.get("currency_symbol") or "₹"
    curr_code = rides_info.get("currency_code") or "INR"
    allowed = {str(p).strip().lower() for p in (providers or []) if str(p).strip()}

    options = []
    excluded_reasons = []
    for r in all_rides:
        prov = str(r.get("provider") or "").strip()
        if allowed and prov.lower() not in allowed:
            continue
        feats = str(r.get("features") or "")
        m_cap = re.search(r"\b(\d+)\s*Seats?\b", feats, re.I)
        rtype = str(r.get("type") or "")
        rcat = str(r.get("category") or "").lower()
        if r.get("passenger_capacity"):
            cap = max(1, int(r["passenger_capacity"]))
        elif m_cap:
            cap = max(1, int(m_cap.group(1)))
        elif "bike" in rtype.lower() or "bike" in rcat:
            cap = 1
        elif "auto" in rtype.lower() or "auto" in rcat:
            cap = 3
        elif "bus" in rtype.lower() or "bus" in rcat:
            cap = 45
        elif any(k in rtype.lower() for k in ("xl", "suv", "van", "alphard")) or rcat == "xl":
            cap = 6
        else:
            cap = 4

        lug_cap = int(r["luggage_capacity"]) if r.get("luggage_capacity") is not None else (
            0 if cap == 1 else (1 if cap <= 3 else (2 if cap == 4 else 4))
        )

        # Strictly reject undersized vehicles
        if pax > cap and cap < 3:
            excluded_reasons.append(f"{prov} {rtype} excluded ({cap}-seat cannot carry {pax} passengers)")
            continue
        if pax == 4 and cap < 4:
            excluded_reasons.append(f"{prov} {rtype} excluded ({cap}-seat cannot carry 4 passengers)")
            continue
        if vehicle_type == "bike" and cap > 2:
            continue
        if vehicle_type == "auto" and "auto" not in rcat and "auto" not in rtype.lower():
            continue
        if vehicle_type == "cab" and (cap < 4 or "bus" in rcat or "rental" in rcat):
            continue
        if vehicle_type == "local_taxi" and rcat not in ("local taxi", "airport cab", "railway station transport"):
            continue
        if vehicle_type == "bus" and "bus" not in rcat:
            continue
        if vehicle_type == "rental" and "rental" not in rcat:
            continue
        if vehicle_type == "xl" and (cap < 6 or "bus" in rcat) and pax <= 6:
            continue

        units = max(1, math.ceil(pax / cap))
        lug_units = max(1, math.ceil(lug / max(1, lug_cap))) if (lug > 0 and lug_cap > 0) else 1
        if lug > 0 and lug_cap == 0:
            excluded_reasons.append(f"{prov} {rtype} excluded (no luggage capacity)")
            continue
        total_units = max(units, lug_units)

        base_inr = r.get("estimated_total_cost") if r.get("estimated_total_cost") is not None else r.get("price_inr")
        r_state = r.get("pricing_state") or ("estimated_fare" if (dist_verified and dist_km is not None and base_inr) else "price_unavailable")

        if dist_verified and dist_km is not None and r_state == "estimated_fare" and base_inr is not None:
            pricing_state = "estimated_fare"
            est_inr = int(base_inr) * total_units
            raw_range = r.get("fare_range_inr") or [int(round(est_inr * 0.92)), int(round(est_inr * 1.25))]
            est_low = int(raw_range[0]) * total_units
            est_high = int(raw_range[1]) * total_units
            fare_label = (
                f"Estimated: {curr_sym}{est_low:,}–{curr_sym}{est_high:,} (avg {curr_sym}{est_inr:,})"
                if curr_code == "INR"
                else r.get("fare_label") or f"Estimated: ~₹{est_low:,}–₹{est_high:,}"
            )
            if total_units > 1 and curr_code != "INR":
                fare_label += f" ({total_units}× units)"
        else:
            pricing_state = "price_unavailable"
            est_inr = None
            est_low = None
            est_high = None
            fare_label = r.get("fare_label") or "Price Unavailable (check live fare in provider app)"

        eta_digits = re.findall(r"\d+", str(r.get("eta") or ""))
        pickup_mins = int(eta_digits[0]) if eta_digits else 8

        rel_score = 3 if pricing_state == "live_quote" else (2 if pricing_state == "estimated_fare" else 1)
        suitability_score = (10 if total_units == 1 else max(1, 7 - total_units)) + (2 if cap * total_units >= pax and lug_cap * total_units >= lug else 0)

        options.append({
            "transport_name": r.get("transport_name") or f"{prov} {rtype}",
            "provider": prov,
            "category": r.get("category") or rtype,
            "vehicle_category": f"{total_units}× {rtype}" if total_units > 1 else rtype,
            "vehicle_raw": rtype,
            "passenger_capacity": cap * total_units,
            "luggage_capacity": lug_cap * total_units,
            "units_needed": total_units,
            "pricing_state": pricing_state,
            "is_live": False,
            "pricing_badge": (
                "Live Quote" if pricing_state == "live_quote"
                else ("Indicative Estimate" if pricing_state == "estimated_fare" else "Price Unavailable")
            ),
            "estimated_min_fare": est_low,
            "estimated_max_fare": est_high,
            "estimated_total_cost": est_inr,
            "estimated_fare_inr": est_inr,
            "fare_range_inr": [est_low, est_high] if est_low is not None else None,
            "fare_breakdown": r.get("fare_breakdown"),
            "fare_label": fare_label,
            "price_source": r.get("price_source") or rides_info.get("tariff_source") or "Regional Benchmark",
            "last_updated": r.get("last_updated") or rides_info.get("tariff_last_updated") or "2026-12-01",
            "additional_charges": r.get("additional_charges") or "",
            "night_surcharge_applied": bool(r.get("night_surcharge_applied", False)),
            "night_surcharge_pct": r.get("night_surcharge_pct", 0),
            "is_rental_package": bool(r.get("is_rental_package", False)),
            "quote_timestamp": None,
            "pickup_eta": r.get("eta") or "Varies by nearby drivers",
            "pickup_mins": pickup_mins,
            "availability_status": r.get("features") or "Open in provider app for real-time confirmation",
            "book_url": r.get("book_url") or rides_info.get("google_maps_url"),
            "suitability_score": suitability_score,
            "reliability_score": rel_score,
        })

    if sort_by == "pickup_time":
        options.sort(key=lambda o: (o["pickup_mins"], -(o["reliability_score"]), o["estimated_fare_inr"] or 999999))
    elif sort_by == "capacity":
        options.sort(key=lambda o: (-o["passenger_capacity"], o["estimated_fare_inr"] or 999999))
    elif sort_by == "best_suitable":
        options.sort(key=lambda o: (-o["suitability_score"], o["estimated_fare_inr"] or 999999, o["pickup_mins"], -o["reliability_score"]))
    else:
        options.sort(key=lambda o: (
            0 if o["units_needed"] == 1 else 1,
            o["estimated_fare_inr"] if o["estimated_fare_inr"] is not None else 999999,
            o["pickup_mins"],
            -o["reliability_score"],
        ))

    comparable_fares = [o["estimated_fare_inr"] for o in options if o["estimated_fare_inr"] is not None and not o.get("is_rental_package")]
    recommendation_label = "No Comparable Fare Available"
    potential_savings_inr = None
    if options:
        top = options[0]
        if top["pricing_state"] == "live_quote":
            recommendation_label = "Lowest Verified Cost"
        elif top["pricing_state"] == "estimated_fare":
            recommendation_label = "Lowest Estimated Fare"
        else:
            recommendation_label = "Most Suitable Option (Price Unavailable)"
        top["is_recommended"] = True
        top["recommendation_badge"] = recommendation_label
        if len(comparable_fares) >= 2:
            potential_savings_inr = max(comparable_fares) - min(comparable_fares)

    return {
        "destination": clean_dest or rides_info.get("country_name") or "Local Area",
        "country_key": rides_info.get("country_key"),
        "tariff_city": rides_info.get("tariff_city"),
        "is_exact_city_tariff": rides_info.get("is_exact_city_tariff"),
        "tariff_source": rides_info.get("tariff_source"),
        "tariff_last_updated": rides_info.get("tariff_last_updated"),
        "time_of_day": rides_info.get("time_of_day", "day"),
        "provider_notice": rides_info.get("provider_notice") or "",
        "pickup": pk,
        "dropoff": dp,
        "passengers": pax,
        "luggage": lug,
        "distance_km": dist_km,
        "duration_mins": dur_mins,
        "distance_verified": dist_verified,
        "route_source": route_source,
        "google_maps_url": rides_info.get("google_maps_url"),
        "recommendation_label": recommendation_label,
        "potential_savings_inr": potential_savings_inr,
        "excluded_reasons": excluded_reasons,
        "options": options,
    }


def execute_registered_tool(tool_name, raw_args=None, session_id="default", memory_path=None):
    """Validates schema and executes one registered tool against real TripTics backends."""
    try:
        args = validate_tool_args(tool_name, raw_args)
    except ValueError as ve:
        return {"success": False, "tool": tool_name, "error": str(ve)}

    try:
        from utils.location_autocomplete import resolve_canonical_place
        if args.get("destination"):
            args["destination"] = resolve_canonical_place(args["destination"])
        if args.get("starting_city"):
            args["starting_city"] = resolve_canonical_place(args["starting_city"])
    except Exception:
        pass

    mem = load_memory(session_id=session_id, memory_path=memory_path)
    active = mem.get("active_plan") or {}

    if tool_name == "get_current_trip":
        return {"success": True, "tool": tool_name, "active_plan": active or None, "ride_state": mem.get("ride_state")}

    if tool_name == "search_destinations":
        res = DestinationDiscoveryAgent().safe_run({
            "starting_city": args.get("starting_city") or active.get("starting_city") or "Visakhapatnam",
            "destination": args.get("query") or "all",
            "days": args.get("days") or active.get("days") or 3,
            "travelers": args.get("travelers") or active.get("travelers") or 2,
            "budget": args.get("budget") or active.get("budget") or 20000,
            "travel_style": args.get("travel_style") or "all",
        })
        return {"success": res.success, "tool": tool_name, "summary": res.summary, "data": res.data}

    if tool_name == "create_trip_plan":
        dest = args["destination"]
        start = args.get("starting_city") or active.get("starting_city") or mem.get("preferences", {}).get("home_city") or "Visakhapatnam"
        days = args.get("days") or 3
        trav = args.get("travelers") or 2
        bud = args.get("budget") or max(15000, days * trav * 2500)
        style = args.get("travel_style") or "all"

        plan_res = TravelPlanningAgent().safe_run({
            "starting_city": start,
            "destination": dest,
            "days": days,
            "travelers": trav,
            "budget": bud,
            "travel_style": style,
        })
        if not plan_res.success:
            return {"success": False, "tool": tool_name, "error": plan_res.summary}

        chosen_dest = plan_res.data.get("chosen_destination", dest)
        itin_struct = build_structured_itinerary(
            chosen_dest, days, trav, bud, state=plan_res.data.get("chosen_state", "")
        )
        snapshot = {
            "starting_city": start,
            "destination": chosen_dest,
            "state": plan_res.data.get("chosen_state", ""),
            "days": days,
            "travelers": trav,
            "budget": bud,
            "estimated_total": itin_struct["cost_breakdown"]["total_estimated"],
            "within_budget": not itin_struct["cost_breakdown"]["over_budget"],
            "selected_attractions": itin_struct["selected_attractions"],
            "locked_attractions": [],
            "itinerary_days": itin_struct["day_cards"],
            "cost_breakdown": itin_struct["cost_breakdown"],
            "diary_trip_id": None,
            "created_via_voice": True,
        }
        saved = save_active_plan(snapshot, archive_existing=bool(active.get("destination")), session_id=session_id, memory_path=memory_path)
        return {
            "success": True,
            "tool": tool_name,
            "active_plan": saved,
            "itinerary": itin_struct,
            "client_action": {
                "type": "navigate_planner",
                "params": {
                    "starting_city": start,
                    "target_state": chosen_dest,
                    "days": days,
                    "travelers": trav,
                    "budget": bud,
                    "budget_currency": "INR",
                },
            },
        }

    if tool_name in ("update_trip_budget", "change_trip_duration", "change_traveler_count"):
        if not active.get("destination"):
            return {"success": False, "tool": tool_name, "error": "No active trip plan to modify. Create a trip plan first."}
        new_budget = args.get("budget", active.get("budget", 15000))
        if tool_name == "change_trip_duration":
            if "delta_days" in args:
                new_days = max(1, min(30, int(active.get("days", 3)) + int(args["delta_days"])))
            else:
                new_days = int(args.get("days") or active.get("days", 3))
        else:
            new_days = int(active.get("days", 3))
        new_trav = int(args.get("travelers") or active.get("travelers", 2))

        itin_struct = build_structured_itinerary(
            active["destination"],
            new_days,
            new_trav,
            new_budget,
            state=active.get("state", ""),
            selected_attractions=active.get("selected_attractions"),
            custom_hotel_nightly=(active.get("selected_hotel") or {}).get("price_per_night"),
        )
        updated = dict(active)
        updated.update({
            "budget": new_budget,
            "days": new_days,
            "travelers": new_trav,
            "estimated_total": itin_struct["cost_breakdown"]["total_estimated"],
            "within_budget": not itin_struct["cost_breakdown"]["over_budget"],
            "itinerary_days": itin_struct["day_cards"],
            "cost_breakdown": itin_struct["cost_breakdown"],
            "diary_trip_id": None,
            "created_via_voice": True,
        })
        saved = save_active_plan(updated, session_id=session_id, memory_path=memory_path)
        return {
            "success": True,
            "tool": tool_name,
            "active_plan": saved,
            "itinerary": itin_struct,
            "changes": f"Updated {active['destination']} plan: {new_days} days, {new_trav} travelers, ₹{new_budget:,} budget.",
        }

    if tool_name in ("add_attraction", "lock_attraction", "remove_attraction", "regenerate_itinerary"):
        dest = args.get("destination") or active.get("destination")
        if not dest:
            return {"success": False, "tool": tool_name, "error": "No active trip destination set."}
        days = int(args.get("days") or active.get("days") or 3)
        trav = int(active.get("travelers") or 2)
        bud = int(active.get("budget") or 15000)
        cur_attrs = list(active.get("selected_attractions") or [])
        locked_attrs = list(active.get("locked_attractions") or [])
        if not cur_attrs:
            cat, _ = _collect_attraction_catalog(dest, active.get("state", ""))
            cur_attrs = [c["name"] for c in cat[: max(3, min(len(cat), days * 2))]]

        what_changed = ""
        if tool_name in ("add_attraction", "lock_attraction"):
            aname = args["attraction_name"]
            if not any(a.lower() == aname.lower() for a in cur_attrs):
                cur_attrs.append(aname)
                what_changed = f"Added attraction '{aname}' to your {dest} itinerary."
            else:
                what_changed = f"Attraction '{aname}' is already in your itinerary."
            if tool_name == "lock_attraction" or args.get("lock"):
                if not any(l.lower() == aname.lower() for l in locked_attrs):
                    locked_attrs.append(aname)
                what_changed += f" 🔒 Locked '{aname}' as a protected must-visit attraction."
        elif tool_name == "remove_attraction":
            aname = args["attraction_name"].lower()
            locked_match = next((l for l in locked_attrs if aname in l.lower() or l.lower() in aname), None)
            if locked_match:
                return {
                    "success": False,
                    "tool": tool_name,
                    "locked_protected": True,
                    "error": f"🔒 '{locked_match}' is locked as a must-visit attraction and cannot be removed automatically.",
                }
            before_len = len(cur_attrs)
            cur_attrs = [a for a in cur_attrs if aname not in a.lower()]
            what_changed = (
                f"Removed attraction matching '{args['attraction_name']}' and recalculated schedule & fees."
                if len(cur_attrs) < before_len
                else f"'{args['attraction_name']}' was not found in the current selection."
            )
        else:
            what_changed = f"Regenerated {days}-day structured itinerary for {dest}."

        itin_struct = build_structured_itinerary(
            dest,
            days,
            trav,
            bud,
            state=active.get("state", ""),
            selected_attractions=cur_attrs,
            custom_hotel_nightly=(active.get("selected_hotel") or {}).get("price_per_night"),
            locked_attractions=locked_attrs,
        )
        updated = dict(active or {"destination": dest})
        updated.update({
            "destination": dest,
            "days": days,
            "travelers": trav,
            "budget": bud,
            "selected_attractions": itin_struct["selected_attractions"],
            "locked_attractions": locked_attrs,
            "itinerary_days": itin_struct["day_cards"],
            "estimated_total": itin_struct["cost_breakdown"]["total_estimated"],
            "within_budget": not itin_struct["cost_breakdown"]["over_budget"],
            "cost_breakdown": itin_struct["cost_breakdown"],
        })
        saved = save_active_plan(updated, session_id=session_id, memory_path=memory_path)
        return {"success": True, "tool": tool_name, "what_changed": what_changed, "active_plan": saved, "itinerary": itin_struct, "locked_attractions": locked_attrs}

    if tool_name == "optimize_trip":
        from utils.agents.trip_rescue import apply_trip_rescue, propose_trip_rescue
        if args.get("confirm") and (mem.get("pending_confirmation") or {}).get("action") == "apply_trip_rescue":
            prop = mem["pending_confirmation"].get("proposal")
            set_session_fields({"pending_confirmation": None}, session_id=session_id, memory_path=memory_path)
            res_apply = apply_trip_rescue(prop, session_id=session_id, memory_path=memory_path)
            return {"tool": tool_name, "applied": True, **res_apply}
        proposal = propose_trip_rescue(
            session_id=session_id,
            memory_path=memory_path,
            protected_attractions=args.get("protected_attractions"),
        )
        if not proposal.get("success"):
            return {"success": False, "tool": tool_name, "error": proposal.get("error", "Could not optimize trip.")}
        set_session_fields(
            {"pending_confirmation": {"action": "apply_trip_rescue", "proposal": proposal}},
            session_id=session_id,
            memory_path=memory_path,
        )
        return {"success": True, "tool": tool_name, "requires_confirmation": True, "proposal": proposal, "message": proposal["summary"]}

    if tool_name == "get_trip_health":
        from utils.agents.trip_rescue import compute_trip_health
        health = compute_trip_health(session_id=session_id, trip_id=args.get("trip_id"), memory_path=memory_path)
        return {"success": True, "tool": tool_name, "health": health}

    if tool_name == "compare_hotels":
        dest = args.get("destination") or active.get("destination") or "Araku"
        mode = args.get("mode") or "best_value"
        if mode not in ALLOWED_HOTEL_MODES:
            mode = "best_value"
        guests = args.get("guests") or active.get("travelers") or 2
        days = int(active.get("days") or 3)
        budget = int(active.get("budget") or 20000)
        stays, rooms, nights = _compute_hotel_recommendations(
            dest,
            mode=mode,
            max_price=args.get("max_price"),
            guests=guests,
            min_rating=args.get("min_rating") or 0.0,
            budget=budget,
            days=days,
        )
        selected_stay = None
        if stays and (args.get("select_top") or args.get("hotel_name")):
            hname = str(args.get("hotel_name") or "").lower()
            selected_stay = next((s for s in stays if hname and hname in str(s.get("name", "")).lower()), stays[0])
            if active.get("destination"):
                itin_struct = build_structured_itinerary(
                    active["destination"],
                    days,
                    guests,
                    budget,
                    state=active.get("state", ""),
                    selected_attractions=active.get("selected_attractions"),
                    custom_hotel_nightly=selected_stay.get("price_per_night"),
                )
                updated = dict(active)
                updated["selected_hotel"] = selected_stay
                updated["estimated_total"] = itin_struct["cost_breakdown"]["total_estimated"]
                updated["within_budget"] = not itin_struct["cost_breakdown"]["over_budget"]
                updated["cost_breakdown"] = itin_struct["cost_breakdown"]
                save_active_plan(updated, session_id=session_id, memory_path=memory_path)

        return {
            "success": True,
            "tool": tool_name,
            "destination": dest,
            "mode": mode,
            "rooms_needed": rooms,
            "nights": nights,
            "hotels": stays[:6],
            "selected_hotel": selected_stay,
        }

    if tool_name == "compare_cabs":
        from integrations import build_default_provider_registry
        ride_state = mem.get("ride_state") or {}
        dest = args.get("destination") or ride_state.get("city") or active.get("destination") or ""
        pk = args.get("pickup") or ride_state.get("pickup_location") or ""
        dp = args.get("dropoff") or ride_state.get("destination") or ""
        pax = args.get("passengers") or ride_state.get("passenger_count") or active.get("travelers") or 2
        lug = args.get("luggage", 1)
        comp = compute_cab_comparison(
            destination=dest,
            pickup=pk,
            dropoff=dp,
            passengers=pax,
            luggage=lug,
            vehicle_type=args.get("vehicle_type") or "",
            budget_preference=args.get("budget_preference") or "lowest_price",
            sort_by=args.get("sort_by") or "lowest_price",
            providers=args.get("providers"),
        )
        comp["provider_registry"] = build_default_provider_registry().describe_all(service_type="ride")
        update_ride_state({
            "city": comp["destination"],
            "pickup_location": comp["pickup"],
            "destination": comp["dropoff"] or None,
            "passenger_count": comp["passengers"],
            "passenger_confirmed": True,
        }, session_id=session_id, memory_path=memory_path)
        return {"success": True, "tool": tool_name, "comparison": comp}

    if tool_name == "show_travel_options":
        origin = args.get("starting_city") or active.get("starting_city") or "Visakhapatnam"
        dest = args.get("destination") or active.get("destination") or "Araku"
        trains = get_train_options(origin, dest) or []
        buses = get_verified_bus_options(origin, dest) or []
        flights_res = search_verified_flights(origin, dest)
        cabs_res = compute_cab_comparison(destination=dest, pickup=f"{origin} Center", dropoff=dest, passengers=active.get("travelers") or 2)
        return {
            "success": True,
            "tool": tool_name,
            "starting_city": origin,
            "destination": dest,
            "trains": trains[:4],
            "buses": buses[:4],
            "flights": (flights_res.get("flights") or [])[:3],
            "flight_note": flights_res.get("route_message"),
            "cabs": cabs_res,
        }

    if tool_name == "save_trip_to_diary":
        if not active.get("destination"):
            return {"success": False, "tool": tool_name, "error": "No active trip plan to save."}
        if not args.get("confirm"):
            set_session_fields({
                "pending_confirmation": {
                    "action": "save_diary",
                    "params": {
                        "starting_city": active.get("starting_city", "Hyderabad"),
                        "destination": active["destination"],
                        "days": active.get("days", 3),
                        "travelers": active.get("travelers", 2),
                        "budget": active.get("budget", 15000),
                    },
                }
            }, session_id=session_id, memory_path=memory_path)
            return {
                "success": True,
                "tool": tool_name,
                "requires_confirmation": True,
                "message": f"Confirm saving {active['destination']} ({active.get('days', 3)} days, ₹{active.get('budget', 15000):,}) to Trip Diary?",
            }
        saved_res = save_plan_to_diary_verified(
            active.get("starting_city", "Hyderabad"),
            active["destination"],
            active.get("days", 3),
            active.get("travelers", 2),
            active.get("budget", 15000),
        )
        return {"success": bool(saved_res.get("verified")), "tool": tool_name, **saved_res}

    if tool_name == "show_expense_summary":
        all_trips = get_all_trips()
        tid = args.get("trip_id") or active.get("diary_trip_id")
        if not tid and active.get("destination") and not active.get("created_via_voice"):
            m = next((t for t in all_trips if t.get("destination", "").lower() == active["destination"].lower()), None)
            tid = m["id"] if m else None
        if not tid and all_trips and not active.get("destination"):
            tid = all_trips[0]["id"]
        details = get_trip_details(tid) if tid else None
        if not details:
            return {"success": False, "tool": tool_name, "error": "No trip diary entries found yet."}
        return {
            "success": True,
            "tool": tool_name,
            "trip_id": tid,
            "destination": details["trip"]["destination"],
            "grand_total": details["grand_total"],
            "prebooked_total": details["prebooked_total"],
            "on_trip_total": details["on_trip_total"],
            "budget": details["budget"],
            "remaining_balance": details["remaining_balance"],
            "over_budget": details["over_budget"],
            "expense_count": len(details.get("all_expenses") or []),
            "recent_expenses": [
                {"title": e.get("title"), "amount": e.get("amount"), "category": e.get("category")}
                for e in (details.get("all_expenses") or [])[-3:]
            ],
        }

    if tool_name == "record_expense":
        from utils.trip_tracker import add_expense as _tracker_add_expense, create_or_update_trip as _tracker_create_trip
        from datetime import date as _date, timedelta as _td
        all_trips = get_all_trips()
        tid = args.get("trip_id") or active.get("diary_trip_id")
        if not tid and active.get("destination") and not active.get("created_via_voice"):
            m = next((t for t in all_trips if t.get("destination", "").lower() == active["destination"].lower()), None)
            tid = m["id"] if m else None
        if not tid and all_trips and not active.get("destination"):
            tid = all_trips[0]["id"]
        if not tid:
            dest_name = active.get("destination") or "Trip"
            start_name = active.get("starting_city") or "Visakhapatnam"
            days_n = int(active.get("days") or 3)
            sd = _date.today().isoformat()
            ed = (_date.today() + _td(days=max(1, days_n - 1))).isoformat()
            tid = _tracker_create_trip(dest_name, sd, ed, origin=start_name, travelers=int(active.get("travelers") or 2), budget=float(active.get("budget") or 15000))

        cat = args.get("category") or "misc"
        expense_title = str(args.get("title") or "Unexpected Expense").strip() or "Unexpected Expense"
        title_lower = expense_title.lower()
        if cat == "misc":
            if any(k in title_lower for k in ("food", "lunch", "dinner", "breakfast", "chai", "coffee", "snack", "meal", "thali", "hotel food")):
                cat = "food"
            elif any(k in title_lower for k in ("cab", "auto", "bus", "train", "flight", "taxi", "uber", "ola", "rapido", "petrol", "fuel")):
                cat = "transport"
            elif any(k in title_lower for k in ("hotel", "room", "stay", "resort", "lodge")):
                cat = "stay_lounge"
            elif any(k in title_lower for k in ("ticket", "entry", "darshan", "museum", "park")):
                cat = "activities_darshan"
            elif any(k in title_lower for k in ("shop", "souvenir", "gift")):
                cat = "shopping"

        exp = _tracker_add_expense(
            trip_id=tid,
            title=expense_title,
            amount=float(args["amount"]),
            category=cat,
            is_prebooked=False,
            payment_mode="Voice Concierge Log",
            notes="Logged via TripTics Voice Concierge",
        )
        if active.get("destination"):
            updated_ap = dict(active)
            updated_ap["diary_trip_id"] = tid
            save_active_plan(updated_ap, session_id=session_id, memory_path=memory_path)
        from utils.agents.trip_rescue import compute_trip_health
        health = compute_trip_health(session_id=session_id, trip_id=tid, memory_path=memory_path)
        details = get_trip_details(tid)
        return {
            "success": True,
            "tool": tool_name,
            "trip_id": tid,
            "destination": details["trip"]["destination"] if details else "",
            "expense": exp,
            "grand_total": details["grand_total"] if details else float(args["amount"]),
            "budget": health["total_budget"],
            "remaining_balance": details["remaining_balance"] if details else 0.0,
            "over_budget": details["over_budget"] if details else False,
            "health": health,
        }

    if tool_name == "find_restaurants":
        dest = args.get("destination") or active.get("destination") or "Visakhapatnam"
        guide = get_destination_master_guide(dest, active.get("state", ""), days=int(active.get("days") or 3))
        foods = guide.get("food_highlights") or []
        return {
            "success": True,
            "tool": tool_name,
            "destination": dest,
            "restaurants": foods[:6],
        }

    if tool_name == "get_weather_info":
        from utils.weather_service import get_weather_forecast
        dest = args.get("destination") or active.get("destination") or "Visakhapatnam"
        w = get_weather_forecast(dest, target_date_str=args.get("date") or None)
        return {
            "success": True,
            "tool": tool_name,
            "destination": dest,
            "weather": w,
        }

    if tool_name == "website_info":
        return {
            "success": True,
            "tool": tool_name,
            "overview": (
                "TripTics is an AI travel concierge across 193+ destinations. "
                "You can plan day-by-day itineraries with verified budgets, compare affordable hotels and Uber/Rapido/Ola cabs, "
                "check live weather and local restaurants, and track trip expenses in your Trip Diary."
            ),
        }

    if tool_name == "navigate_to_page":
        raw_page = str(args.get("page") or "/planner").strip()
        page = NAV_ROUTE_ALIASES.get(raw_page.lower(), raw_page)
        if not is_safe_internal_url(page):
            return {"success": False, "tool": tool_name, "error": f"Navigation target '{raw_page}' is blocked by security policy."}
        return {
            "success": True,
            "tool": tool_name,
            "target_url": page,
            "client_action": {"type": "navigate_url", "url": page, "delay_ms": 700, "label": f"Opening {page}"},
        }

    return {"success": False, "tool": tool_name, "error": "Unsupported tool."}


def gemini_reason_over_tools(user_message, active_plan=None, language="en-IN", gemini_client=None):
    """
    Optional LLM planner using the modern `google-genai` SDK (`GEMINI_MODEL` defaulting to
    `gemini-3.5-flash-lite`). Selects a restricted registered tool name + typed args JSON.
    Returns None cleanly if unconfigured, timed out, or unparseable so deterministic engine handles it.
    """
    api_key = read_env_secret("GEMINI_API_KEY")
    if not api_key and gemini_client is None:
        return None
    primary_model = read_env_secret("GEMINI_MODEL", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite"

    try:
        from google import genai
        from google.genai import types
    except ImportError:
        return None

    client = gemini_client or genai.Client(api_key=api_key)
    tool_list_txt = "\n".join(
        f"- {name}: {spec['description']} Params: {list(spec['properties'].keys())}"
        for name, spec in TOOL_SCHEMAS.items()
    )
    sys_prompt = (
        "You are TripTics Voice Travel Concierge intent planner. "
        "Support English, Telugu, Tenglish (Romanized Telugu like 'nunchi', 'cheyyi', 'chupinchu', 'kavali'), and Hindi. "
        "Return ONLY valid JSON: {\"tool\": <registered_tool_or_null>, \"args\": {...}, \"missing_slot\": <string_or_null>, \"reply_lang\": \"en-IN|te-IN|hi-IN\"}.\n"
        f"Available tools:\n{tool_list_txt}"
    )
    ctx_txt = json.dumps({
        "active_plan": {k: active_plan.get(k) for k in ("starting_city", "destination", "days", "travelers", "budget") if active_plan} if active_plan else None,
        "ui_language": language,
        "user_message": str(user_message or ""),
    }, ensure_ascii=False)

    models_to_try = [primary_model] if gemini_client is not None else list(dict.fromkeys([primary_model, "gemini-2.5-flash", "gemini-2.0-flash"]))
    for mname in models_to_try:
        try:
            resp = client.models.generate_content(
                model=mname,
                contents=ctx_txt,
                config=types.GenerateContentConfig(
                    system_instruction=sys_prompt,
                    temperature=0.1,
                    response_mime_type="application/json",
                ),
            )
            raw = (getattr(resp, "text", None) or "").strip()
            if not raw:
                continue
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                tname = parsed.get("tool")
                if tname and tname not in TOOL_SCHEMAS:
                    parsed["tool"] = None
                parsed["model_used"] = mname
                return parsed
        except Exception:
            continue
    return None


def _build_cards_from_tool_result(tool_name, args, res, active_after):
    """Maps a validated tool execution result into rich UI cards for the Voice Concierge panel."""
    from urllib.parse import quote_plus
    cards = []
    if not res or not res.get("success"):
        return cards

    ap = res.get("active_plan") or active_after or {}
    dest = ap.get("destination") or args.get("destination") or "Destination"
    days = int(ap.get("days") or args.get("days") or 3)
    trav = int(ap.get("travelers") or args.get("travelers") or 2)
    bud = int(ap.get("budget") or args.get("budget") or 20000)

    if tool_name == "optimize_trip" and res.get("proposal"):
        prop = res["proposal"]
        cards.append({
            "type": "rescue",
            "title": f"Trip Rescue Proposal · {prop.get('destination', dest)}",
            "original_cost": int(round(prop.get("original_estimated_cost", 0))),
            "revised_cost": int(round(prop.get("revised_estimated_cost", 0))),
            "savings": int(round(prop.get("estimated_savings", 0))),
            "budget": int(round(prop.get("budget", bud))),
            "remaining_budget": int(round(prop.get("remaining_budget", 0))),
            "remaining_deficit": int(round(prop.get("remaining_deficit", 0))),
            "feasible": bool(prop.get("feasible", False)),
            "protected_attractions": prop.get("protected_attractions") or [],
            "changes": prop.get("changed_options") or [],
            "requires_confirmation": True,
            "confirm_text": "Apply Trip Rescue",
            "cancel_text": "Keep Current Plan",
        })
        return cards

    if res.get("requires_confirmation"):
        cards.append({
            "type": "confirmation",
            "title": "Confirm Saving to Trip Diary",
            "detail": res.get("message") or f"Save {dest} ({days} days, ₹{bud:,}) to Trip Diary?",
            "confirm_text": "Yes, Save Trip",
            "cancel_text": "Cancel",
        })
        return cards

    if res.get("verified") and res.get("trip_id"):
        cards.append({
            "type": "links",
            "title": "Trip Diary Updated",
            "links": [{"label": "Open Trip Diary", "url": f"/trip-diary?trip_id={res['trip_id']}"}],
        })

    itin = res.get("itinerary")
    if itin and isinstance(itin, dict) and itin.get("day_cards"):
        cb = itin.get("cost_breakdown") or {}
        est_tot = int(cb.get("total_estimated") or ap.get("estimated_total") or bud)
        cards.append({
            "type": "itinerary",
            "title": f"{days}-Day Itinerary · {ap.get('starting_city', 'Origin')} → {dest}",
            "subtitle": f"{trav} traveler{'s' if trav > 1 else ''} • Est. ₹{est_tot:,}" + (
                f" (Remaining ₹{int(cb['remaining_budget']):,})" if cb.get("remaining_budget") is not None else ""
            ),
            "days": [
                {
                    "day_number": d.get("day_number"),
                    "highlights": [s.get("title") for s in (d.get("slots") or [])[:3] if s.get("title")],
                }
                for d in itin["day_cards"][:4]
            ],
            "apply_params": {
                "starting_city": ap.get("starting_city") or "Visakhapatnam",
                "target_state": dest,
                "days": days,
                "travelers": trav,
                "budget": bud,
                "budget_currency": "INR",
            },
        })

    if tool_name == "compare_hotels" and res.get("hotels"):
        hotels = res["hotels"]
        cards.append({
            "type": "stays",
            "title": f"Recommended Stays · {res.get('destination', dest)}",
            "subtitle": f"{res.get('rooms_needed', 1)} room(s) • {str(res.get('mode', 'best_value')).replace('_', ' ').title()}",
            "items": [
                {
                    "name": h.get("name"),
                    "rating": h.get("rating") or h.get("rating_label") or "Unverified",
                    "address": h.get("address") or res.get("destination", dest),
                    "book_url": h.get("book_url") or f"/hotels?location={quote_plus(str(res.get('destination', dest)))}",
                    "external": bool(h.get("book_url", "").startswith("http")),
                }
                for h in hotels[:3]
            ],
            "more_url": f"/hotels?location={quote_plus(str(res.get('destination', dest)))}",
        })

    if tool_name in ("compare_cabs", "show_travel_options") and res.get("comparison"):
        comp = res["comparison"]
        opts = comp.get("options") or []
        cards.append({
            "type": "rides",
            "title": f"Cab Comparison · {comp.get('pickup', 'Pickup')} → {comp.get('dropoff', 'Drop')}",
            "subtitle": f"{comp.get('recommendation_label', 'Estimated')} • {comp.get('passengers', trav)} pax",
            "items": [
                {
                    "provider": o.get("provider"),
                    "vehicle": f"{o.get('vehicle')} ({o.get('passenger_capacity')} seats)",
                    "price": str(o.get("price_label") or "Estimated").replace("₹", "INR "),
                    "book_url": o.get("book_url"),
                }
                for o in opts[:4]
            ],
            "compare_urls": [o.get("book_url") for o in opts[:3] if o.get("book_url")],
            "maps_url": comp.get("maps_url"),
        })

    if tool_name == "show_expense_summary":
        cards.append({
            "type": "analytics",
            "title": f"Expenses · {res.get('destination', dest)}",
            "metrics": [
                {"label": "Total Spent", "value": f"₹{int(round(res.get('grand_total', 0))):,}"},
                {"label": "Trip Budget", "value": f"₹{int(round(res.get('budget', 0))):,}"},
                {"label": "Remaining", "value": f"₹{int(round(res.get('remaining_balance', 0))):,}"},
            ],
            "action_label": "Open Trip Diary",
            "action_url": f"/trip-diary?trip_id={res.get('trip_id', '')}",
        })

    if tool_name == "record_expense" and res.get("expense"):
        exp = res["expense"]
        h = res.get("health") or {}
        cards.append({
            "type": "health" if h else "analytics",
            "title": f"Expense Recorded · ₹{int(round(exp.get('amount', 0))):,}",
            "status": h.get("status", "ORANGE"),
            "status_label": h.get("status_label", "Expense Logged"),
            "utilization_pct": h.get("utilization_pct", 0),
            "budget": int(round(h.get("total_budget", res.get("budget", 0)))),
            "actual_expenses": int(round(h.get("actual_expenses", res.get("grand_total", 0)))),
            "estimated_remaining": int(round(h.get("estimated_remaining_costs", 0))),
            "projected_total": int(round(h.get("projected_total_expenditure", res.get("grand_total", 0)))),
            "remaining_budget": int(round(h.get("remaining_budget", res.get("remaining_balance", 0)))),
            "rescue_recommended": bool(h.get("rescue_recommended")),
            "locked_attractions": h.get("locked_attractions") or [],
            "metrics": [
                {"label": "Item", "value": str(exp.get("title", "Expense"))},
                {"label": "Total Spent", "value": f"₹{int(round(res.get('grand_total', 0))):,}"},
                {"label": "Projected Total", "value": f"₹{int(round(h.get('projected_total_expenditure', res.get('grand_total', 0)))):,}"},
            ],
            "action_label": "Run Trip Rescue" if h.get("rescue_recommended") else "View in Trip Diary",
            "action_url": "/trip-rescue" if h.get("rescue_recommended") else f"/trip-diary?trip_id={res.get('trip_id', '')}",
        })

    if tool_name == "get_trip_health" and res.get("health"):
        h = res["health"]
        cards.append({
            "type": "health",
            "title": f"Trip Health Monitor · {h.get('destination', dest)}",
            "status": h.get("status", "GREEN"),
            "status_label": h.get("status_label", "Healthy"),
            "utilization_pct": h.get("utilization_pct", 0),
            "budget": int(round(h.get("total_budget", bud))),
            "actual_expenses": int(round(h.get("actual_expenses", 0))),
            "estimated_remaining": int(round(h.get("estimated_remaining_costs", 0))),
            "projected_total": int(round(h.get("projected_total_expenditure", 0))),
            "remaining_budget": int(round(h.get("remaining_budget", 0))),
            "rescue_recommended": bool(h.get("rescue_recommended")),
            "locked_attractions": h.get("locked_attractions") or [],
            "action_label": "Open Trip Rescue" if h.get("rescue_recommended") else "Open Trip Diary",
            "action_url": "/trip-rescue" if h.get("rescue_recommended") else "/trip-diary",
        })

    if tool_name == "find_restaurants" and res.get("restaurants"):
        cards.append({
            "type": "stays",
            "title": f"Dining & Food · {res.get('destination', dest)}",
            "subtitle": "Regional dishes & popular spots",
            "items": [
                {
                    "name": r.get("name") or r.get("dish") or "Local Specialty",
                    "rating": r.get("type") or "Dining",
                    "address": r.get("place") or r.get("description") or res.get("destination", dest),
                    "book_url": f"/results?destination={quote_plus(str(res.get('destination', dest)))}",
                    "external": False,
                }
                for r in res["restaurants"][:4]
            ],
        })

    if tool_name == "get_weather_info" and res.get("weather"):
        w = res["weather"]
        cards.append({
            "type": "weather",
            "title": f"Weather · {res.get('destination', dest)}",
            "condition": w.get("condition", "Fair Weather"),
            "temp": f"{w.get('temp_max', '--')}°C / {w.get('temp_min', '--')}°C",
            "backups": [],
        })

    return cards


def _strip_json_fences(raw_text):
    s = str(raw_text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.IGNORECASE | re.DOTALL).strip()
    return s


def _extract_followup_slots(raw_msg):
    """Extracts days / travelers / budget cleanly when user answers a clarifying question directly."""
    low = str(raw_msg or "").lower()
    word_nums = {
        "one": 1, "oka": 1, "ek": 1, "two": 2, "rendu": 2, "do": 2,
        "three": 3, "moodu": 3, "teen": 3, "four": 4, "naalugu": 4, "char": 4,
        "five": 5, "aidu": 5, "paanch": 5, "six": 6, "aaru": 6, "chhe": 6,
    }
    norm = low
    for w, n in word_nums.items():
        norm = re.sub(rf"\b{w}\b", str(n), norm)

    out = {}
    m_days = re.search(r"\b(\d{1,2})\s*(?:days?|nights?|rojulu|din)\b", norm)
    if m_days:
        out["days"] = max(1, min(30, int(m_days.group(1))))
    m_pax = re.search(r"\b(\d{1,2})\s*(?:people|persons?|pax|friends?|members?|travelers?|travellers?|guests?|mandi|log)\b", norm)
    if m_pax:
        out["travelers"] = max(1, min(100, int(m_pax.group(1))))
    m_bud = re.search(r"(?:₹|rs\.?|inr|budget|under|within)?\s*(\d{3,7})\b", norm)
    if m_bud and int(m_bud.group(1)) >= 500:
        out["budget"] = int(m_bud.group(1))
    # Pure number follow-up (e.g., "3" or "four")
    m_bare = re.fullmatch(r"\s*(\d{1,2})\s*", norm)
    if m_bare:
        out["_bare_number"] = int(m_bare.group(1))
    return out


_EXPLICIT_NAV_RE = re.compile(
    r"\b(take me to|go to|open|navigate to|direct me to|redirect me to|send me to|bring me to|visit|redirect to|launch|show me|switch to)\s+(?:my\s+|the\s+)?(home|main page|ai trip planner|trip planner|planner|hotels|stays|budget hotels|top rated hotels|best value hotels|cabs|rides|transport|cab comparison|trip diary|diary|expense tracker|expenses|razorpay|payments|payment|official statement|statement|analytics dashboard|analytics|dashboard|results|itinerary|account|profile|sign in|signin|login|sign up|signup|register|forgot password|reset password|admin console|admin dashboard|admin login|admin|booking|book)(?:\s+page|\s+section|\s+tab)?\b",
    re.IGNORECASE,
)
_TENGLISH_NAV_RE = re.compile(
    r"\b(home|main page|ai trip planner|trip planner|planner|hotels|stays|cabs|rides|transport|trip diary|diary|expenses|razorpay|payment|dashboard|analytics|results|itinerary|account|profile|sign in|login|register|admin console|admin|booking)\b(?:\s+page|\s+tab)?.*\b(?:open chey|open karo|navigate|vellu|vellali|chupinchu|pettu|ki\s+po|dikhao|chalo|kholo)\b",
    re.IGNORECASE,
)


def run_gemini_concierge_turn(
    user_message,
    language="en-IN",
    session_id="default",
    page_context=None,
    stt_confidence=1.0,
    memory_path=None,
    gemini_client=None,
):
    """
    Primary Groq + Google Gemini (`google-genai`) AI travel concierge turn handler.
    - Full sentence intent classification across 12 travel & website categories.
    - Strict allowlisted navigation (never mistakes 'tell me about this website' for a URL).
    - Deterministic multi-turn slot merging & correction preservation.
    - Executes real TripTics backend tools (planner, hotels, cabs, restaurants, weather, Trip Diary & expenses).
    """
    from utils.location_autocomplete import resolve_canonical_place
    from utils.travel_memory import set_session_fields, append_turn, list_saved_plans

    lang = normalize_lang(language)
    is_tenglish_ui = (str(language or "").strip().lower() == "tenglish")
    raw_clean = re.sub(r"\s+", " ", str(user_message or "").strip())
    low_raw = raw_clean.lower()
    if not raw_clean:
        return {"success": False, "error": "Please speak or type a travel request.", "reply": "Please speak or type a travel request."}

    mem = load_memory(session_id=session_id, memory_path=memory_path)
    active = mem.get("active_plan") or {}
    pending_q = mem.get("pending_question") or {}
    pending_conf = mem.get("pending_confirmation")
    page_ctx = page_context if isinstance(page_context, dict) else {}

    # 1) Confirmation gate handling (Trip Rescue apply OR Trip Diary save OR external booking launch)
    if pending_conf and pending_conf.get("action") in ("save_diary", "open_booking", "apply_trip_rescue"):
        if any(w in low_raw for w in ("yes", "confirm", "apply", "save", "ok", "okay", "sure", "proceed", "avunu", "haan", "cheyyi")):
            p_args = pending_conf.get("params") or {}
            act_type = pending_conf.get("action")
            if act_type == "apply_trip_rescue":
                from utils.agents.trip_rescue import apply_trip_rescue
                prop = pending_conf.get("proposal")
                set_session_fields({"pending_confirmation": None}, session_id=session_id, memory_path=memory_path)
                applied_res = apply_trip_rescue(prop, session_id=session_id, memory_path=memory_path)
                if not applied_res.get("success"):
                    msg = applied_res.get("error") or "Could not apply Trip Rescue."
                    return {"success": False, "language": lang, "reply": msg, "speech_text": msg, "executed_tools": [], "tasks": [], "cards": []}
                h_after = applied_res.get("health") or {}
                prot = applied_res.get("protected_attractions") or []
                msg = (
                    f"Applied Trip Rescue for **{active.get('destination', 'your trip')}**! "
                    f"Revised projected total is **₹{int(round(applied_res.get('revised_estimated_cost') or 0)):,}** "
                    f"(Savings: **₹{int(round(applied_res.get('estimated_savings') or 0)):,}**, "
                    f"Health Status: **{h_after.get('status', 'GREEN')}**). "
                    + (f"Protected must-visit spots preserved: **{', '.join(prot)}**." if prot else "")
                )
                cards = _build_cards_from_tool_result("get_trip_health", {}, {"success": True, "health": h_after}, applied_res.get("active_plan"))
                append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
                append_turn("assistant", msg, lang=lang, agents_used=["TripRescue"], cards=cards, session_id=session_id, memory_path=memory_path)
                return {
                    "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
                    "provider": "google_gemini", "executed_tools": ["optimize_trip"], "tasks": [], "cards": cards,
                    "active_plan": applied_res.get("active_plan"),
                    "health": h_after,
                    "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
                }
            set_session_fields({"pending_confirmation": None}, session_id=session_id, memory_path=memory_path)
            if act_type == "open_booking":
                url = p_args.get("url") or "/travel/cabs"
                msg = f"Confirmed! Opening {p_args.get('label', 'your booking link')} now."
                c_act = {"type": "open_url" if url.startswith("http") else "navigate_url", "url": url, "delay_ms": 400}
                append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
                append_turn("assistant", msg, lang=lang, agents_used=["GoogleGemini"], session_id=session_id, memory_path=memory_path)
                return {
                    "success": True, "language": lang, "reply": msg, "speech_text": msg,
                    "provider": "google_gemini", "executed_tools": ["navigate_to_page"], "tasks": [], "cards": [],
                    "client_action": c_act, "active_plan": active or None,
                    "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
                }
            saved_res = save_plan_to_diary_verified(
                p_args.get("starting_city", active.get("starting_city", "Hyderabad")),
                p_args.get("destination", active.get("destination", "Araku")),
                p_args.get("days", active.get("days", 3)),
                p_args.get("travelers", active.get("travelers", 2)),
                p_args.get("budget", active.get("budget", 15000)),
            )
            tid = saved_res["trip_id"]
            if active:
                active["diary_trip_id"] = tid
                save_active_plan(active, session_id=session_id, memory_path=memory_path)
            msg = f"Saved and verified in your **Trip Diary** (`{tid}`) for **{p_args.get('destination', active.get('destination'))}**."
            cards = [{"type": "links", "title": "Trip Diary Updated", "links": [{"label": "Open Trip Diary", "url": f"/trip-diary?trip_id={tid}"}]}]
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", msg, lang=lang, agents_used=["GoogleGemini"], cards=cards, session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
                "provider": "google_gemini", "executed_tools": ["save_trip_to_diary"], "tasks": [], "cards": cards,
                "active_plan": active or None, "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }
        if any(w in low_raw for w in ("no", "cancel", "stop", "vaddu", "nahi")):
            set_session_fields({"pending_confirmation": None}, session_id=session_id, memory_path=memory_path)
            msg = "No problem — cancelled that action. Your current trip plan remains intact."
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", msg, lang=lang, agents_used=["GoogleGemini"], session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": msg, "speech_text": msg,
                "provider": "google_gemini", "executed_tools": [], "tasks": [], "cards": [],
                "active_plan": active or None, "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }

    # 2) Ask Google Gemini (`google-genai`) to understand full sentence & classify intent + slots
    api_key = read_env_secret("GEMINI_API_KEY")
    gem_decision = None
    if api_key or gemini_client is not None:
        try:
            from google import genai
            from google.genai import types
            client = gemini_client or genai.Client(api_key=api_key)
            primary_model = read_env_secret("GEMINI_MODEL", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite"
            tool_list_txt = "\n".join(
                f"- {name}: {spec['description']} Params: {list(spec['properties'].keys())}"
                for name, spec in TOOL_SCHEMAS.items()
            )
            recent_hist = [
                {"role": t.get("role"), "text": str(t.get("text") or "")[:220]}
                for t in (mem.get("history") or [])[-6:]
            ]
            sys_prompt = (
                "You are TripTics Concierge powered by Google Gemini and Groq Whisper.\n"
                "RULES:\n"
                "1. Understand full sentence meaning across English (including Indian English), Telugu, Tenglish ('nunchi', 'ki', 'rojulu', 'mandi', 'cheyyi', 'chupinchu'), and Hindi.\n"
                "2. Classify intent accurately among: general conversation, website_info, destination_discovery (search_destinations), hotel_recommendations (compare_hotels), restaurant_recommendations (find_restaurants), itinerary_generation (create_trip_plan), budget_planning (update_trip_budget), expense_tracking (record_expense / show_expense_summary / get_trip_health), trip_rescue (optimize_trip), trip_modifications (change_trip_duration / change_traveler_count / add_attraction / lock_attraction / remove_attraction), booking_assistance (compare_cabs / show_travel_options), weather_info (get_weather_info), or website_navigation (navigate_to_page).\n"
                "3. CRITICAL: NEVER use navigate_to_page for questions like 'Tell me about this website', 'What is Trip Tics?', or 'How does Razorpay work?'. Use tool='website_info' or tool=null instead. ONLY use navigate_to_page when user explicitly asks to go to, open, or be directed to an app page ('/planner', '/results', '/hotels', '/travel/cabs', '/trip-diary', '/trip-diary#razorpay-checkout-card', '/dashboard', '/account', '/login', '/register', '/forgot-password', '/admin', '/book').\n"
                "4. Multi-turn memory: ALWAYS merge pending_question.partial_args and recent_history with the user's reply. Never re-ask a slot already answered. For a brand-new trip plan missing destination, days, or travelers (and not already in pending_question.partial_args), set awaiting_slot ('destination' | 'days' | 'travelers'), preserve known args in `args`, and ask for that one missing item concisely.\n"
                "5. Corrections like 'Actually, make it five travellers' must call change_traveler_count (preserving other active_plan details).\n"
                "6. Correct phonetic speech typos for Indian places ('Rajamandri'->'Rajahmundry', 'Vishakhapatnam'->'Visakhapatnam', 'Aruku'->'Araku').\n"
                "7. Keep replies concise, helpful, and natural in the user's language (`reply_lang`). If `preferred_reply_style` is 'Tenglish', reply naturally in warm Tenglish (conversational Telugu written in English script, e.g. 'Trip Diary ki vacham!').\n"
                "Return ONLY valid JSON: "
                "{\"intent\": <intent_label>, \"tool\": <registered_tool_or_null>, \"args\": {...}, \"awaiting_slot\": <null|'destination'|'days'|'travelers'>, \"reply\": <concise reply>, \"reply_lang\": \"en-IN|te-IN|hi-IN\"}.\n"
                f"Available tools:\n{tool_list_txt}"
            )
            ctx_payload = json.dumps({
                "ui_language": lang,
                "preferred_reply_style": "Tenglish (Telugu written naturally in English script)" if is_tenglish_ui else lang,
                "active_plan": {k: active.get(k) for k in ("starting_city", "destination", "days", "travelers", "budget", "selected_attractions") if active.get(k)} if active else None,
                "pending_question": pending_q or None,
                "page_context": {"path": page_ctx.get("path"), "destination": page_ctx.get("destination")},
                "recent_history": recent_hist,
                "user_message": raw_clean,
            }, ensure_ascii=False)
            models_to_try = [primary_model] if gemini_client is not None else list(dict.fromkeys([primary_model, "gemini-2.5-flash-lite", "gemini-2.5-flash", "gemini-2.0-flash"]))
            for mname in models_to_try:
                try:
                    resp = client.models.generate_content(
                        model=mname,
                        contents=ctx_payload,
                        config=types.GenerateContentConfig(
                            system_instruction=sys_prompt,
                            temperature=0.1,
                            response_mime_type="application/json",
                        ),
                    )
                    raw_json = _strip_json_fences(getattr(resp, "text", None) or "")
                    if raw_json:
                        parsed_gem = json.loads(raw_json)
                        if isinstance(parsed_gem, dict):
                            gem_decision = parsed_gem
                            gem_decision["model_used"] = mname
                            break
                except Exception:
                    continue
        except Exception:
            gem_decision = None

    # Safe Groq LLM backup tier (when Gemini hits 503/429 quota or is unconfigured)
    if gem_decision is None and gemini_client is None:
        groq_key = read_env_secret("GROQ_API_KEY")
        if groq_key:
            try:
                from groq import Groq
                gclient = Groq(api_key=groq_key, timeout=12.0)
                g_tools = "\n".join(f"- {name}: {spec['description']}" for name, spec in TOOL_SCHEMAS.items())
                g_sys = (
                    "You are TripTics Concierge. Understand English, Telugu, Tenglish, and Hindi. "
                    "Return ONLY valid JSON: {\"intent\": str, \"tool\": <registered_tool_or_null>, \"args\": {...}, "
                    "\"awaiting_slot\": <null|'destination'|'days'|'travelers'>, \"reply\": str, \"reply_lang\": \"en-IN|te-IN|hi-IN\"}.\n"
                    f"Available tools:\n{g_tools}"
                )
                g_ctx = json.dumps({"active_plan": active or None, "user_message": raw_clean, "ui_language": lang}, ensure_ascii=False)
                for gm in ("openai/gpt-oss-120b", "qwen/qwen3.8-27b"):
                    try:
                        gres = gclient.chat.completions.create(
                            model=gm,
                            messages=[{"role": "system", "content": g_sys}, {"role": "user", "content": g_ctx}],
                            temperature=0.1,
                            response_format={"type": "json_object"},
                            max_tokens=450,
                        )
                        gtxt = _strip_json_fences(gres.choices[0].message.content or "")
                        if gtxt:
                            gparsed = json.loads(gtxt)
                            if isinstance(gparsed, dict):
                                gem_decision = gparsed
                                gem_decision["model_used"] = f"groq:{gm}"
                                break
                    except Exception:
                        continue
            except Exception:
                pass

    # Safe free local Ollama tier (when Gemini & Groq are unavailable/unconfigured), before deterministic fallback
    if gem_decision is None and gemini_client is None:
        try:
            from services.ollama_service import ollama_chat_json
            oll_tool_list = "\n".join(
                f"- {name}: {spec['description']}"
                for name, spec in TOOL_SCHEMAS.items()
            )
            oll_sys = (
                "You are TripTics Concierge (local AI mode). Support English, Telugu, Hindi, and Tenglish. "
                "Return ONLY JSON: {\"intent\": str, \"tool\": <registered_tool_or_null>, \"args\": {...}, "
                "\"awaiting_slot\": <null|'destination'|'days'|'travelers'>, \"reply\": str, \"reply_lang\": \"en-IN|te-IN|hi-IN\"}.\n"
                f"Tools:\n{oll_tool_list}"
            )
            oll_prompt = json.dumps({"active_plan": active or None, "user_message": raw_clean, "ui_language": lang}, ensure_ascii=False)
            oll_res = ollama_chat_json(oll_prompt, oll_sys, timeout_sec=10.0)
            if isinstance(oll_res, dict) and (oll_res.get("tool") in TOOL_SCHEMAS or oll_res.get("reply")):
                gem_decision = oll_res
                gem_decision["model_used"] = f"ollama:{oll_res.get('_ollama_model', 'qwen')}"
        except Exception:
            pass

    # Deterministic fallback when neither Gemini nor Ollama is available
    if gem_decision is None:
        from utils.agents.orchestrator import orchestrate_voice_turn
        res_fb = orchestrate_voice_turn(
            user_message=user_message,
            language=language,
            session_id=session_id,
            page_context=page_context,
            stt_confidence=stt_confidence,
            memory_path=memory_path,
        )
        res_fb["tasks"] = []
        return res_fb

    reply_lang = normalize_lang(gem_decision.get("reply_lang") or lang)
    tool_name = gem_decision.get("tool")
    raw_args = dict(gem_decision.get("args") or {})
    awaiting_slot = gem_decision.get("awaiting_slot") or gem_decision.get("missing_slot")

    # 3) Safety guard against false navigation (Part 4) + universal explicit route binding
    nav_match = _EXPLICIT_NAV_RE.search(low_raw)
    te_nav_match = _TENGLISH_NAV_RE.search(low_raw)
    matched_nav_alias = (nav_match.group(2).lower() if nav_match else (te_nav_match.group(1).lower() if te_nav_match else ""))
    explicit_nav_intent = bool(nav_match or te_nav_match or ("navigate" in low_raw and is_safe_internal_url(NAV_ROUTE_ALIASES.get(str(raw_args.get("page") or "").strip().lower(), str(raw_args.get("page") or "").strip().lower()))))
    is_info_question = bool(re.search(r"\b(about|explain|what is|how does|features)\b", low_raw) and not explicit_nav_intent)

    if matched_nav_alias and not is_info_question and tool_name in (None, "", "navigate_to_page", "website_info"):
        tool_name = "navigate_to_page"
        raw_args["page"] = NAV_ROUTE_ALIASES.get(matched_nav_alias, "/planner")

    if tool_name == "navigate_to_page":
        req_page = str(raw_args.get("page") or "").strip().lower()
        mapped_page = NAV_ROUTE_ALIASES.get(req_page, req_page)
        about_question = ("about" in low_raw or "explain" in low_raw or "what is" in low_raw or "features" in low_raw) and not explicit_nav_intent
        if about_question or (req_page in ("about", "about this website", "website", "info", "features")) or not is_safe_internal_url(mapped_page):
            if about_question or req_page in ("about", "about this website", "website", "info", "features"):
                tool_name = "website_info"
                raw_args = {"topic": "TripTics"}
            elif nav_match:
                raw_args["page"] = NAV_ROUTE_ALIASES.get(nav_match.group(2).lower(), "/planner")
            elif te_nav_match:
                raw_args["page"] = NAV_ROUTE_ALIASES.get(te_nav_match.group(1).lower(), "/planner")
            else:
                # Never error with 'Navigation target blocked' on ordinary conversation
                tool_name = None
        else:
            raw_args["page"] = mapped_page

    # 4) Deterministic Multi-Turn Slot Merging (Part 5)
    partial = dict(pending_q.get("partial_args") or {})
    inferred_slots = _extract_followup_slots(raw_clean)
    merged_args = {**partial}
    for k, v in raw_args.items():
        if v not in (None, ""):
            merged_args[k] = v

    # Map bare/follow-up numeric answer to whichever slot pending_question asked
    waiting_for = pending_q.get("awaiting_slot")
    if waiting_for == "days" and "days" not in merged_args:
        if "days" in inferred_slots:
            merged_args["days"] = inferred_slots["days"]
        elif "_bare_number" in inferred_slots:
            merged_args["days"] = max(1, min(30, inferred_slots["_bare_number"]))
    elif waiting_for == "travelers" and "travelers" not in merged_args:
        if "travelers" in inferred_slots:
            merged_args["travelers"] = inferred_slots["travelers"]
        elif "_bare_number" in inferred_slots:
            merged_args["travelers"] = max(1, min(100, inferred_slots["_bare_number"]))
    else:
        for sk in ("days", "travelers", "budget"):
            if sk in inferred_slots and sk not in merged_args:
                merged_args[sk] = inferred_slots[sk]

    # Canonicalize phonetic place names cleanly before validation/execution
    if merged_args.get("destination"):
        merged_args["destination"] = resolve_canonical_place(merged_args["destination"])
    if merged_args.get("starting_city"):
        merged_args["starting_city"] = resolve_canonical_place(merged_args["starting_city"])

    # Expense quick-bind & category normalization so free-text labels never trigger enum errors
    if (tool_name == "record_expense") or (
        not tool_name
        and re.search(r"\b(?:spent|spend|expense|paid|kharchu|kharch)\b", low_raw)
        and re.search(r"\b(\d{2,7})\b", low_raw)
    ):
        tool_name = "record_expense"
        awaiting_slot = None
        if not merged_args.get("amount"):
            m_amt = re.search(r"(?:₹|rs\.?|inr|spent|paid|expense)?\s*(\d{2,7})\b", low_raw)
            if m_amt:
                merged_args["amount"] = float(m_amt.group(1))
        if not merged_args.get("title"):
            merged_args["title"] = "Unexpected Expense" if "unexpected" in low_raw else "Trip Expense"
        raw_cat = str(merged_args.get("category") or "").strip().lower()
        valid_cats = {"food", "transport", "stay_lounge", "activities_darshan", "shopping", "misc"}
        if raw_cat not in valid_cats:
            if any(k in raw_cat for k in ("food", "meal", "dining", "lunch", "dinner", "breakfast", "snack")):
                merged_args["category"] = "food"
            elif any(k in raw_cat for k in ("cab", "auto", "taxi", "bus", "train", "flight", "travel", "transit")):
                merged_args["category"] = "transport"
            elif any(k in raw_cat for k in ("stay", "hotel", "lodge", "room", "resort", "lounge")):
                merged_args["category"] = "stay_lounge"
            elif any(k in raw_cat for k in ("ticket", "darshan", "activity", "activities", "entry", "sightseeing")):
                merged_args["category"] = "activities_darshan"
            elif any(k in raw_cat for k in ("shop", "souvenir", "gift")):
                merged_args["category"] = "shopping"
            else:
                merged_args["category"] = "misc"

    # If user is continuing a pending create_trip_plan flow, enforce clean slot progression
    if pending_q.get("pending_intent") == "create_trip_plan" and not tool_name:
        tool_name = "create_trip_plan"

    if tool_name == "create_trip_plan":
        if not merged_args.get("destination") and active.get("destination") and not awaiting_slot:
            merged_args["destination"] = active["destination"]
        # Determine next genuinely missing essential slot without ever re-asking answered ones
        next_missing = None
        if not merged_args.get("destination"):
            next_missing = "destination"
        elif not merged_args.get("days"):
            next_missing = "days"
        elif not merged_args.get("travelers"):
            next_missing = "travelers"

        if next_missing or awaiting_slot in ("destination", "days", "travelers"):
            ask_slot = next_missing or awaiting_slot
            # Never re-ask a slot we ALREADY captured in merged_args!
            if ask_slot and merged_args.get(ask_slot):
                ask_slot = next_missing
            if ask_slot:
                set_session_fields(
                    {"pending_question": {"pending_intent": "create_trip_plan", "awaiting_slot": ask_slot, "partial_args": merged_args}},
                    session_id=session_id,
                    memory_path=memory_path,
                )
                prompts_by_slot = {
                    "destination": "Which destination would you like to visit?",
                    "days": f"How many days would you like for your trip to {merged_args.get('destination', 'this destination')}?",
                    "travelers": "How many travelers will be going?",
                }
                msg = str(gem_decision.get("reply") or prompts_by_slot.get(ask_slot, "Could you share a bit more detail?")).strip()
                append_turn("user", raw_clean, lang=reply_lang, session_id=session_id, memory_path=memory_path)
                append_turn("assistant", msg, lang=reply_lang, agents_used=["GoogleGemini"], session_id=session_id, memory_path=memory_path)
                return {
                    "success": True, "language": reply_lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg, max_chars=360),
                    "provider": "google_gemini", "model_used": gem_decision.get("model_used"),
                    "intent": gem_decision.get("intent") or "itinerary_generation",
                    "executed_tools": [], "tasks": [], "cards": [], "awaiting_slot": ask_slot,
                    "partial_plan": merged_args,
                    "active_plan": active or None, "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
                }

    elif awaiting_slot and (not tool_name or tool_name not in TOOL_SCHEMAS):
        set_session_fields(
            {"pending_question": {"pending_intent": "create_trip_plan", "awaiting_slot": awaiting_slot, "partial_args": merged_args}},
            session_id=session_id,
            memory_path=memory_path,
        )
        msg = str(gem_decision.get("reply") or "Could you clarify a bit more?").strip()
        append_turn("user", raw_clean, lang=reply_lang, session_id=session_id, memory_path=memory_path)
        append_turn("assistant", msg, lang=reply_lang, agents_used=["GoogleGemini"], session_id=session_id, memory_path=memory_path)
        return {
            "success": True, "language": reply_lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg, max_chars=360),
            "provider": "google_gemini", "model_used": gem_decision.get("model_used"),
            "executed_tools": [], "tasks": [], "cards": [],
            "active_plan": active or None, "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
        }

    # 5) Execute validated backend tool
    executed_tools = []
    cards = []
    client_action = None
    exec_res = None
    active_after = active
    reply_text = str(gem_decision.get("reply") or "").strip()

    # Handle explicit theme toggle voice commands cleanly
    if re.search(r"\b(dark\s*mode|dark\s*theme)\b", low_raw) and not re.search(r"\b(stay|hotel|trip)\b", low_raw):
        client_action = {"type": "set_theme", "theme": "dark", "label": "Switched TripTics to Dark Mode"}
        reply_text = "Switched TripTics to **Dark Mode**."
        tool_name = None
    elif re.search(r"\b(light\s*mode|light\s*theme)\b", low_raw) and not re.search(r"\b(dark\s*mode|dark\s*theme)\b", low_raw):
        client_action = {"type": "set_theme", "theme": "light", "label": "Switched TripTics to Light Mode"}
        reply_text = "Switched TripTics to **Light Mode**."
        tool_name = None

    if tool_name and tool_name in TOOL_SCHEMAS:
        set_session_fields({"pending_question": None}, session_id=session_id, memory_path=memory_path)
        args = merged_args
        if tool_name in ("compare_hotels", "compare_cabs", "show_travel_options", "find_restaurants", "get_weather_info") and not args.get("destination"):
            if active.get("destination"):
                args["destination"] = active["destination"]
        if tool_name == "compare_cabs" and not args.get("passengers") and active.get("travelers"):
            args["passengers"] = active["travelers"]
        if tool_name == "compare_hotels" and not args.get("guests") and active.get("travelers"):
            args["guests"] = active["travelers"]

        if tool_name in ("add_attraction", "lock_attraction"):
            if any(w in low_raw for w in ("don't remove", "dont remove", "do not remove", "lock", "must visit", "must-visit", "protect", "keep")):
                args["lock"] = True
        if tool_name == "optimize_trip":
            if "borra caves" in low_raw and not args.get("protected_attractions"):
                args["protected_attractions"] = ["Borra Caves"]

        exec_res = execute_registered_tool(tool_name, args, session_id=session_id, memory_path=memory_path)
        if exec_res.get("success"):
            executed_tools.append(tool_name)
            mem_after = load_memory(session_id=session_id, memory_path=memory_path)
            active_after = exec_res.get("active_plan") or mem_after.get("active_plan") or active
            cards = _build_cards_from_tool_result(tool_name, args, exec_res, active_after)
            client_action = exec_res.get("client_action")

            if tool_name == "website_info":
                reply_text = exec_res["overview"]
            elif tool_name == "optimize_trip":
                prop = exec_res.get("proposal") or {}
                reply_text = prop.get("summary") or exec_res.get("message") or reply_text
                if exec_res.get("requires_confirmation"):
                    reply_text += "\n\nSay **Yes confirm** or click **Apply Trip Rescue** to apply these changes."
            elif tool_name == "get_trip_health":
                h = exec_res.get("health") or {}
                reply_text = (
                    f"Trip Health for **{h.get('destination', 'your trip')}**: **{h.get('status')}** ({h.get('status_label')}). "
                    f"Actual spent: **₹{int(round(h.get('actual_expenses', 0))):,}**, "
                    f"Estimated remaining: **₹{int(round(h.get('estimated_remaining_costs', 0))):,}**, "
                    f"Projected total: **₹{int(round(h.get('projected_total_expenditure', 0))):,}** vs ₹{int(round(h.get('total_budget', 0))):,} budget ({h.get('utilization_pct', 0)}%)."
                )
            elif tool_name == "show_expense_summary":
                reply_text = (
                    f"For **{exec_res.get('destination', 'your trip')}**, you have spent **₹{int(round(exec_res.get('grand_total', 0))):,}** so far "
                    f"across {exec_res.get('expense_count', 0)} entries "
                    f"(Budget: ₹{int(round(exec_res.get('budget', 0))):,}, Remaining: **₹{int(round(exec_res.get('remaining_balance', 0))):,}**)."
                )
            elif tool_name == "record_expense":
                exp = exec_res.get("expense") or {}
                h = exec_res.get("health") or {}
                reply_text = (
                    f"Added **₹{int(round(exp.get('amount', 0))):,}** for **{exp.get('title', 'Expense')}** ({exp.get('category', 'misc')}) to **{exec_res.get('destination', 'your trip')}**. "
                    f"Total spent is now **₹{int(round(exec_res.get('grand_total', 0))):,}** · Projected total: **₹{int(round(h.get('projected_total_expenditure', 0))):,}** "
                    f"(Trip Health: **{h.get('status', 'GREEN')}**)."
                )
                if h.get("rescue_recommended"):
                    reply_text += " Your projected spend exceeds your budget — say **Optimize my trip** to launch Trip Rescue."
            elif tool_name == "get_weather_info":
                w = exec_res.get("weather") or {}
                reply_text = f"Weather in **{exec_res.get('destination')}**: **{w.get('condition', 'Fair')}**, High {w.get('temp_max', '--')}°C / Low {w.get('temp_min', '--')}°C."
            elif tool_name == "find_restaurants":
                names = ", ".join(r.get("name") or r.get("dish") for r in (exec_res.get("restaurants") or [])[:3] if (r.get("name") or r.get("dish")))
                reply_text = reply_text or (f"Top dining recommendations in **{exec_res.get('destination')}**: {names}." if names else f"Dining guide ready for **{exec_res.get('destination')}**.")
            elif tool_name in ("update_trip_budget", "change_trip_duration", "change_traveler_count") and active_after.get("destination"):
                reply_text = exec_res.get("changes") or reply_text
                client_action = {
                    "type": "navigate_planner",
                    "delay_ms": 1400,
                    "params": {
                        "starting_city": active_after.get("starting_city") or "Visakhapatnam",
                        "target_state": active_after["destination"],
                        "days": active_after.get("days", 3),
                        "travelers": active_after.get("travelers", 2),
                        "budget": active_after.get("budget", 15000),
                        "budget_currency": "INR",
                    },
                }
            elif not reply_text:
                reply_text = exec_res.get("what_changed") or exec_res.get("changes") or exec_res.get("message") or f"Updated your {active_after.get('destination', 'trip')} plan."
            elif exec_res.get("selected_hotel"):
                sh = exec_res["selected_hotel"]
                rem = (active_after.get("cost_breakdown") or {}).get("remaining_budget")
                reply_text += f"\n\nSelected **{sh.get('name')}**" + (f" (Remaining budget: **₹{int(rem):,}**)." if rem is not None else ".")

            # Confirmation gate before opening external cab/hotel booking URLs via voice
            if tool_name == "compare_cabs" and any(w in low_raw for w in ("book", "reserve", "pay")):
                set_session_fields(
                    {
                        "pending_confirmation": {
                            "action": "open_booking",
                            "params": {"url": "/travel/cabs", "label": f"Cab Comparison for {args.get('destination', active.get('destination', ''))}"},
                        }
                    },
                    session_id=session_id,
                    memory_path=memory_path,
                )
                reply_text += "\n\nWould you like me to open the cab booking page to proceed?"
        else:
            reply_text = exec_res.get("error") or reply_text or "Could not complete that step — please verify the destination and details."
    elif not reply_text:
        reply_text = "I am your TripTics AI Travel Concierge. Ask me to plan a trip, recommend hotels or restaurants, track expenses, or open a section."

    append_turn("user", raw_clean, lang=reply_lang, session_id=session_id, memory_path=memory_path)
    append_turn("assistant", reply_text, lang=reply_lang, agents_used=["GoogleGemini"], cards=cards, session_id=session_id, memory_path=memory_path)

    from utils.agents.trip_rescue import compute_trip_health as _compute_health_tail
    health_tail = (
        exec_res.get("health")
        if isinstance(exec_res, dict) and exec_res.get("health")
        else (_compute_health_tail(session_id=session_id, memory_path=memory_path) if active_after else None)
    )

    return {
        "success": True,
        "language": reply_lang,
        "intent": gem_decision.get("intent"),
        "reply": reply_text,
        "speech_text": strip_markdown_for_speech(reply_text, max_chars=360),
        "provider": "google_gemini",
        "model_used": gem_decision.get("model_used"),
        "agents_used": ["GoogleGemini"],
        "executed_tools": executed_tools,
        "tasks": [],
        "cards": cards,
        "client_action": client_action,
        "active_plan": active_after or None,
        "health": health_tail,
        "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
    }
