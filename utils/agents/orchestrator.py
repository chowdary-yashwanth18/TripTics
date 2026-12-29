# ============================================================
# utils/agents/orchestrator.py  -  Concierge Agent Orchestrator
# ============================================================
"""
Zero-API-key Conversational Travel Concierge & Agentic Orchestrator for TripTics.
- Understands natural, conversational, multi-slot requests in English, Telugu, and Hindi
- Maintains full session context & asks only for genuinely missing essential details
- Executes genuine TripTics backends (planner, budget, stays, dining, rides, weather,
  currency, analytics, and Trip Diary) and verifies post-conditions
- Supports hands-free navigation (`client_action`) for non-technical users
- Enforces confirmation gates for persistent Trip Diary writes & anti-fabrication rules
"""

import math
import re
from urllib.parse import quote_plus

from utils.agents.accommodation_agent import AccommodationResearchAgent
from utils.agents.analytics_currency_agent import AnalyticsCurrencyAgent
from utils.agents.base import canonical_place_name, normalize_lang, strip_markdown_for_speech
from utils.agents.budget_guardian import BudgetGuardianAgent
from utils.agents.discovery_agent import DestinationDiscoveryAgent
from utils.agents.emergency_agent import EmergencyReplanningAgent
from utils.agents.group_agent import GroupCoordinationAgent
from utils.agents.planner_agent import TravelPlanningAgent
from utils.agents.trip_mutator import (
    add_activities_to_itinerary,
    reorganize_itinerary_for_weather,
    replace_expensive_hotel,
    save_plan_to_diary_verified,
)
from utils.bus_service import get_verified_bus_options
from utils.data_loader import load_destinations
from utils.destination_guide import get_destination_master_guide
from utils.geography import get_distance, get_distance_details
from utils.hotel_generator import generate_hotels, normalize_location
from utils.places_api import get_tourist_attractions
from utils.rides import _resolve_real_road_route, detect_ride_country_key, generate_ride_options
from utils.state_info import STATE_INFO
from utils.train_service import get_train_options
from utils.travel_memory import (
    append_turn,
    list_saved_plans,
    load_memory,
    reset_session,
    resume_saved_plan,
    save_active_plan,
    set_session_fields,
    update_preferences,
    update_ride_state,
)

_WORD_NUMS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "panch": 5,
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5,
    "ఒక": 1, "రెండు": 2, "మూడు": 3, "నాలుగు": 4, "ఐదు": 5,
    "oka": 1, "rendu": 2, "moodu": 3, "naalugu": 4, "nalugu": 4, "aidu": 5, "aaru": 6, "edu": 7, "padi": 10,
}

_TENGLISH_WORDS = {
    "nunchi", "cheyyi", "chey", "chupinchu", "kavali", "mandi", "rojulu",
    "tagginchu", "penchu", "ekkuva", "takkuva", "manchi", "entha", "manaki",
    "unnai", "cheppu", "vellali", "poyye", "oka", "rendu", "moodu", "naalugu", "nalugu",
}

_KNOWN_LOCATIONS_CACHE = None


def _known_locations():
    global _KNOWN_LOCATIONS_CACHE
    if _KNOWN_LOCATIONS_CACHE is None:
        df = load_destinations()
        locs = (
            set(df["Destination"].dropna().astype(str).tolist())
            | set(df["State"].dropna().astype(str).tolist())
            | set(STATE_INFO.keys())
        )
        locs |= {
            "araku", "araku valley", "vizag", "visakhapatnam", "kakinada", "rajahmundry",
            "vijayawada", "tirupati", "goa", "munnar", "ooty", "coorg", "jaipur",
            "udaipur", "hyderabad", "bengaluru", "bangalore", "chennai", "mumbai",
            "delhi", "kerala", "manali", "shimla", "rishikesh", "varanasi",
            "dubai", "paris", "bali",
        }
        _KNOWN_LOCATIONS_CACHE = sorted(locs, key=len, reverse=True)
    return _KNOWN_LOCATIONS_CACHE


def _parse_num_token(tok):
    t = str(tok or "").strip().lower()
    if t.isdigit():
        return int(t)
    return _WORD_NUMS.get(t)


_BUDGET_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_BUDGET_UNITS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}


def _extract_budget_inr(text):
    low = re.sub(r"\s+", " ", str(text or "").lower()).strip()
    # Normalize STT space-separated thousands like "50 000" -> "50000" or "1 50 000" -> "150000"
    low = re.sub(r"\b(\d{1,2})\s+(\d{2})\s+(000)\b", r"\1\2\3", low)
    low = re.sub(r"\b(\d{1,3})\s+(000)\b", r"\1\2", low)

    # Range like "20k to 25k", "50 to 60 thousand", or "between 20000 and 25000" -> pick upper limit
    m_rk = re.search(r"(\d+(?:\.\d+)?)\s*(?:k|thousand)?\s*(?:to|and|-)\s*(\d+(?:\.\d+)?)\s*(?:k|thousand)\b", low)
    if m_rk:
        return int(float(m_rk.group(2)) * 1000)
    m_range = re.search(r"(?:between|from)?\s*([\d,]{4,7})\s*(?:and|to|-)\s*([\d,]{4,7})\b", low)
    if m_range:
        v1 = int(m_range.group(1).replace(",", ""))
        v2 = int(m_range.group(2).replace(",", ""))
        if 500 <= v1 <= v2:
            return v2

    # Lakhs: "1.5 lakh", "2 lakhs", "one lakh", "half a lakh"
    if "half a lakh" in low or "half lakh" in low:
        return 50000
    m_lakh = re.search(r"(\d+(?:\.\d+)?)\s*(?:lakhs?|lacs?)\b", low)
    if m_lakh:
        return int(float(m_lakh.group(1)) * 100000)
    for lw, lv in (("one", 100000), ("two", 200000), ("three", 300000), ("four", 400000), ("five", 500000)):
        if re.search(rf"\b{lw}\s+(?:lakhs?|lacs?)\b", low):
            return lv

    # Spoken English word thousands: "fifty thousand", "twenty five thousand", "seventy-five thousand"
    m_wt = re.search(
        r"\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[-\s]+(one|two|three|four|five|six|seven|eight|nine))?\s+thousands?\b",
        low,
    )
    if m_wt:
        val = _BUDGET_TENS[m_wt.group(1)] + (_BUDGET_UNITS.get(m_wt.group(2), 0) if m_wt.group(2) else 0)
        return val * 1000
    m_wu = re.search(
        r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)\s+thousands?\b",
        low,
    )
    if m_wu:
        return _BUDGET_UNITS[m_wu.group(1)] * 1000

    # Numeric "50k" or "50 thousand"
    m_k = re.search(r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(?:k|thousands?)\b", low)
    if m_k:
        return int(float(m_k.group(1)) * 1000)
    m_curr = re.search(
        r"(?:₹|rs\.?|inr|budget(?:\s+(?:to|of|is|under|within|around))?|under|within|below)\s*([\d,]{3,8})",
        low,
    )
    if m_curr:
        val = int(m_curr.group(1).replace(",", ""))
        return _normalize_stt_budget(val, low)
    m_big = re.search(r"\b(\d[\d,]{3,7})\b", text)
    if m_big:
        val = int(m_big.group(1).replace(",", ""))
        if val >= 500:
            return _normalize_stt_budget(val, low)
    return None


def _normalize_stt_budget(val, low):
    """Fixes Web Speech STT joining two range numbers (e.g. '20-25000' -> '2025000')."""
    if 1000000 <= val <= 9999999 and not any(w in low for w in ("lakh", "lac", "crore", "million")):
        s = str(val)
        m = re.match(r"^(\d{2})(\d{2}000)$", s)
        if m and 10 <= int(m.group(1)) < int(m.group(2)[:2]):
            return int(m.group(2))
    return val


def _extract_relative_days(text):
    """Detects relative duration adjustments such as 'extend by 2 days' or 'reduce by 1 day'."""
    low = str(text or "").lower()
    num_pat = r"(\d{1,2}|one|two|three|four|five|six|seven)"
    m_inc = re.search(rf"\b(?:extend|add|increase)\s+(?:it\s+|the\s+trip\s+)?by\s+{num_pat}\s+(?:more\s+)?(?:day|days|night|nights)\b|\badd\s+{num_pat}\s+more\s+(?:day|days|night|nights)\b", low)
    if m_inc:
        tok = m_inc.group(1) or m_inc.group(2)
        n = _parse_num_token(tok)
        if n:
            return n
    m_dec = re.search(rf"\b(?:reduce|shorten|cut|trim|decrease)\s+(?:it\s+|the\s+trip\s+)?by\s+{num_pat}\s+(?:day|days|night|nights)\b", low)
    if m_dec:
        n = _parse_num_token(m_dec.group(1))
        if n:
            return -n
    return 0


def _extract_days(text):
    # Strip negated durations and relative deltas before matching absolute days
    low = re.sub(
        r"\bnot\s+(?:like\s+|a\s+)?(?:\d{1,2}|one|two|three|four|five|six|seven)\s*[-\s]*(?:day|days|night|nights)\b",
        " ",
        str(text or "").lower(),
    )
    if _extract_relative_days(low) != 0:
        return None, None

    # Handle ranges like "three or four days" or "3 or 4 days"
    m_range = re.search(
        r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:or|to|-)\s+(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\s*[-\s]*(?:day|days)\b",
        low,
    )
    if m_range:
        d1 = _parse_num_token(m_range.group(1))
        d2 = _parse_num_token(m_range.group(2))
        if d1 and d2:
            return max(1, min(30, d1)), max(1, min(30, d2))

    # Prefer explicit "N day(s)" over "N night(s)" (e.g. "2 nights and 3 days" -> 3)
    m_day_num = re.search(r"\b(\d{1,2})\s*[-\s]*(?:day|days|roju|rojulu|రోజు|రోజులు|రోజుల|दिन|दिनों)\b", low)
    if m_day_num:
        return max(1, min(30, int(m_day_num.group(1)))), None

    # Handle common STT slip "tree days" -> 3 days when immediately followed by day/days
    if re.search(r"\btree\s*[-\s]*days?\b", low):
        return 3, None

    for word, val in _WORD_NUMS.items():
        if re.search(rf"\b{re.escape(word)}\s*[-\s]*(?:day|days|roju|rojulu|రోజు|రోజులు|రోజుల|दिन)\b", low):
            return val, None
        if word in text and any(w in text for w in ("రోజు", "दिन")):
            return val, None

    m_dur = re.search(r"\bduration\s+(?:of|is|:)?\s*(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\b", low)
    if m_dur:
        dv = _parse_num_token(m_dur.group(1))
        if dv:
            return max(1, min(30, dv)), None

    # Fallback to "N night(s)" or natural expressions ("a couple of days", "weekend", "a week")
    m_night = re.search(r"\b(\d{1,2})\s*[-\s]*(?:night|nights)\b", low)
    if m_night:
        return max(1, min(30, int(m_night.group(1)))), None
    for word, val in _WORD_NUMS.items():
        if re.search(rf"\b{re.escape(word)}\s*[-\s]*(?:night|nights)\b", low):
            return val, None
    if re.search(r"\b(?:a\s+)?couple\s+of\s+(?:days|nights)\b|\bweekend\b", low):
        return 2, None
    m_wk = re.search(r"\b(a|1|2|two|three|3)\s+weeks?\b", low)
    if m_wk:
        wk_n = 1 if m_wk.group(1) in ("a", "1") else (_parse_num_token(m_wk.group(1)) or 1)
        return max(1, min(30, wk_n * 7)), None
    return None, None


def _normalize_stt_transcript(text):
    """Cleans spoken fillers, Indian place spelling variants, and common Web Speech homophones."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s:
        return ""
    # Strip conversational filler prefixes & mid-sentence hesitation particles
    s = re.sub(r"^(?:uh+|um+|erm+|ah+|well|so|basically|actually(?=,)|kindly|please)\s+", "", s, flags=re.I)
    s = re.sub(r"\b(?:uh+|um+|erm+)\b[,\s]*", " ", s, flags=re.I)
    # Pronunciation & spelling normalizations for Indian English STT
    s = re.sub(r"\b(?:iskon|iscon|ishkon)\b", "ISKCON", s, flags=re.I)
    s = re.sub(r"\bjawahar\s+lal\b", "Jawaharlal", s, flags=re.I)
    s = re.sub(r"\b(?:radisson\s+blue)\b", "Radisson Blu", s, flags=re.I)
    # Contextual Web Speech homophone fixes: "for/tree/to" near traveler or day counts
    s = re.sub(
        r"\b(me\s+and|there\s+are|all|with|make\s+it|update\s+to|change\s+to)\s+for(?=\s+(?:of\s+us|friends?|people|persons|members?|travelers?|travellers?|passengers?)\b)",
        r"\1 four",
        s,
        flags=re.I,
    )
    s = re.sub(
        r"\btree(?=\s*(?:days?|nights?|friends?|of\s+us|people|persons|members?|travelers?|travellers?|passengers?)\b)",
        "three",
        s,
        flags=re.I,
    )
    s = re.sub(
        r"\b(me\s+and|there\s+are|all|with|make\s+it|just|only)\s+to(?=\s+(?:of\s+us|friends?|people|persons|members?|travelers?|travellers?|passengers?)\b)",
        r"\1 two",
        s,
        flags=re.I,
    )
    return re.sub(r"\s+", " ", s).strip()


def _extract_passenger_details(text, awaiting_slot=None, stt_confidence=1.0):
    """
    Strictly distinguishes total group size vs accompanying companions,
    handles explicit corrections ("actually, make it three"), and detects ambiguity.
    """
    low = _normalize_stt_transcript(text).lower()
    uncertain_hedge = bool(re.search(r"\b(?:around|about|approx|approximately|maybe|roughly)\b", low))
    try:
        low_conf = float(stt_confidence) < 0.55
    except (TypeError, ValueError):
        low_conf = False

    is_correction = bool(
        re.search(
            r"\b(?:actually|sorry|wait|correction|change\s+(?:it|the\s+count|passengers?|travelers?)?\s*to|"
            r"update\s+(?:it|passengers?|travelers?)?\s*to|make\s+it|set\s+(?:it|passengers?|travelers?)?\s*to|"
            r"no[,\s]+(?:make\s+it|only|just|there\s+are))\b",
            low,
        )
    )

    num_pat = (
        r"(\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
        r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty)"
    )

    def _ret(count, source, needs_confirm=False):
        cnt = max(1, min(100, int(count))) if count else None
        return {
            "passenger_count": cnt,
            "is_correction": is_correction,
            "is_ambiguous": False,
            "needs_confirm": bool(needs_confirm or (cnt is not None and low_conf)),
            "source": source,
            "clarify_text": None,
        }

    if any(w in low for w in ("solo", "alone", "just me", "only me", "myself only")):
        return _ret(1, "solo")

    # 1) "Four people including me" / "Three friends including me" -> exact N (do NOT add 1)
    m_incl = re.search(
        rf"\b{num_pat}\s+(?:people|persons|friends?|members?|travelers?|travellers?|passengers?|adults?|of\s+us)?\s*(?:including|inclusive\s+of|counting)\s+(?:me|myself)\b",
        low,
    )
    if m_incl:
        n = _parse_num_token(m_incl.group(1))
        if n:
            return _ret(n, "including_me", needs_confirm=uncertain_hedge)

    # 2) "2 adults and 2 kids/children"
    m_split = re.search(rf"\b{num_pat}\s*adults?\s*(?:and|with|\+|plus)\s*{num_pat}\s*(?:kids?|children|child)\b", low)
    if m_split:
        a = _parse_num_token(m_split.group(1)) or 0
        k = _parse_num_token(m_split.group(2)) or 0
        if a + k > 0:
            return _ret(a + k, "adults_and_kids", needs_confirm=uncertain_hedge)

    # 3) Explicit accompanying companions: "Me and four friends" (5), "with three friends" (4)
    m_comp = re.search(
        rf"(?:\b(?:along\s+with|together\s+with|with)|(?:\b(?:i\s+and|me\s+and|myself\s+and))(?:\s+plus)?)\s+(?:my\s+|our\s+)?{num_pat}(?:\s+of\s+(?:my|our)|\s+more|\s+other)?\s*(?:friends?|family(?:\s+members?)?|relatives?|colleagues?|cousins?|buddies|teammates?|guys|companions?|people|persons|kids?|children)",
        low,
    )
    if m_comp:
        n = _parse_num_token(m_comp.group(1))
        if n:
            return _ret(n + 1, "companions_plus_speaker", needs_confirm=uncertain_hedge)

    # 4) Explicit "make it three", "actually there are only three of us", "change passengers to 4"
    m_set_pax = re.search(
        rf"\b(?:travelers|travellers|traveler|traveller|people|persons|passengers|guests|members|pax)\s+(?:count\s+)?(?:to|is|are|=|:)?\s*{num_pat}\b",
        low,
    )
    if m_set_pax:
        n = _parse_num_token(m_set_pax.group(1))
        if n:
            return _ret(n, "explicit_set_pax", needs_confirm=uncertain_hedge)

    # 5) Explicit total-group expressions: "There are four of us", "all four of us", "family of 5", "we are 4"
    m_group = re.search(
        rf"\b(?:family|group)\s+of\s+{num_pat}\b|\b(?:there\s+are\s+(?:only|just)?\s*|all\s+|for\s+|just\s+the\s+|the\s+)?{num_pat}\s+of\s+us\b|\bwe\s+are\s+(?:only\s+|just\s+)?{num_pat}\b",
        low,
    )
    if m_group:
        tok = m_group.group(1) or m_group.group(2) or m_group.group(3)
        n = _parse_num_token(tok)
        if n:
            return _ret(n, "group_total", needs_confirm=uncertain_hedge)

    # 6) Explicit count with noun: "five people", "4 members", "two people", "4 friends"
    m = re.search(
        rf"\b{num_pat}\s*(?:travelers|travellers|traveler|traveller|traveles|travels|people|persons|person|pax|adults|adult|members|member|guests|guest|friends|friend|passengers|passenger|mandi|manushulu|మంది|लोग)\b",
        low,
    )
    if m:
        n = _parse_num_token(m.group(1))
        if n:
            return _ret(n, "count_noun", needs_confirm=uncertain_hedge)

    # 7) Explicit correction phrasing without noun: "Actually, make it three." / "No, just 3" / "Actually, only 3"
    if is_correction:
        m_corr = re.search(
            rf"(?:make\s+it|change\s+(?:it\s+)?to|update\s+(?:it\s+)?to|actually[,\s]+(?:there\s+are\s+)?(?:only|just)?|no[,\s]+(?:only|just)?|sorry[,\s]+(?:only|just)?)\s+{num_pat}(?!\s*(?:days?|nights?|hours?|weeks?|km|k|thousand|lakh|rupees?)\b)",
            low,
        )
        if m_corr:
            n = _parse_num_token(m_corr.group(1))
            if n:
                return _ret(n, "correction_bare_num", needs_confirm=low_conf)

    # 8) Bare number reply when awaiting passenger_count or travelers clarification: "Four." / "4" / "Just two."
    if awaiting_slot in ("passenger_count", "travelers"):
        m_ans = re.search(rf"^\s*(?:just|only|total|around|about)?\s*{num_pat}(?:\s+(?:people|persons|passengers|members|travelers|travellers|mandi|of\s+us|only|total|please))?\s*[.!?]*$", low)
        if m_ans:
            n = _parse_num_token(m_ans.group(1))
            if n:
                return _ret(n, "clarify_answer", needs_confirm=low_conf or uncertain_hedge)

    # 9) Singular companion: "with my wife/husband/partner/friend"
    if re.search(r"\b(?:with|along\s+with|me\s+and)\s+(?:my\s+)?(?:wife|husband|partner|spouse|girlfriend|boyfriend|friend|brother|sister|mom|dad)\b", low):
        return _ret(2, "singular_companion")

    if re.search(r"\b(?:for\s+a\s+couple|as\s+a\s+couple|couple\s+trip|honeymoon\s+couple|couple\s+of\s+us)\b", low):
        return _ret(2, "couple")

    # 10) Unnumbered companion phrase -> ambiguous, do NOT guess
    if re.search(r"\b(?:with|me\s+and)\s+(?:my|some|a\s+few|several)?\s*friends?\b", low):
        return {
            "passenger_count": None,
            "is_correction": is_correction,
            "is_ambiguous": True,
            "needs_confirm": False,
            "source": "unnumbered_friends",
            "clarify_text": "How many passengers will be travelling in total (including you)?",
        }

    return {
        "passenger_count": None,
        "is_correction": is_correction,
        "is_ambiguous": False,
        "needs_confirm": False,
        "source": "none",
        "clarify_text": None,
    }


def _extract_travelers(text):
    return _extract_passenger_details(text)["passenger_count"]


_MULTILINGUAL_LOCATIONS = {
    "విశాఖపట్నం": "Visakhapatnam", "విశాఖ": "Visakhapatnam", "కాకినాడ": "Kakinada",
    "అరకు": "Araku", "హైదరాబాద్": "Hyderabad", "తిరుపతి": "Tirupati", "గోవా": "Goa",
    "విజయవాడ": "Vijayawada", "మనాలి": "Manali", "జైపూర్": "Jaipur",
    "विशाखापत्तनम": "Visakhapatnam", "काकीनाडा": "Kakinada", "अराकु": "Araku",
    "हैदराबाद": "Hyderabad", "तिरुपति": "Tirupati", "गोवा": "Goa",
    "जयपुर": "Jaipur", "मनाली": "Manali", "उदयपुर": "Udaipur",
    "दिल्ली": "Delhi", "मुंबई": "Mumbai", "बेंगलुरु": "Bengaluru", "चेन्नई": "Chennai",
}

_NON_DEST_TOKENS = {
    "my", "the", "a", "an", "this", "that", "trip", "plan", "itinerary", "vacation",
    "tour", "budget", "stay", "stays", "hotel", "hotels", "resort", "resorts", "room",
    "rooms", "dining", "food", "restaurant", "restaurants", "eat", "ride", "rides", "cab", "cabs", "taxi", "taxis",
    "auto", "autos", "bike", "bikes", "scooter", "scooters", "uber", "ola", "rapido",
    "service", "services", "local", "app", "apps", "tab", "tabs", "different",
    "provider", "providers", "open", "launch", "compare", "booking", "nearby", "nearest", "city",
    "diary", "trip diary", "analytics", "dashboard",
    "weather", "rain", "storm", "atm", "atms", "adventure", "activities", "activity",
    "options", "option", "best", "feasible", "good", "cheap", "cheaper", "expensive",
    "next page", "page", "home", "english", "telugu", "hindi", "inr", "usd", "eur",
    "friends", "family", "people", "persons", "travelers", "travellers", "days", "day",
    "nights", "night", "weeks", "week", "hours", "hour", "or", "and", "more", "extra",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "twelve", "fifteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred",
    "thousand", "thousands", "lakh", "lakhs", "lac", "lacs", "crore", "bucks", "couple", "solo", "rupees", "dollars",
    "anywhere", "anywhere in the world", "india", "world", "save", "confirm", "cancel",
    "go", "visit", "explore", "book", "locate", "me", "us", "want", "going", "travel",
    "head", "fly", "drive", "start", "starting", "duration", "someone", "something",
    "see", "reach", "find", "check", "staying", "visiting", "exploring",
    "hi", "hello", "hey", "ok", "okay", "i", "we", "you", "they", "to", "from", "all",
    "approx", "approximately", "about", "like", "almost", "total", "show", "space", "places",
    "those", "these", "everything", "nothing", "something", "somewhere", "anywhere", "there",
    "here", "so", "that", "which", "what", "when", "where", "how", "should", "could", "would",
    "suggest", "tell", "give", "planning", "planned", "of", "by", "with", "within", "around",
}

_STOP_LOOKAHEAD = (
    r"(?=\s+(?:for|of|from|to|with|within|under|below|above|around|approx|approximately|"
    r"budget|total|duration|during|days|day|nights|night|travelers|travellers|traveles|"
    r"people|friends|family|and|or|so|that|suggest|show|tell|find|book|check|stay|stays|"
    r"hotel|hotels|dining|cab|ride|on|by|\d)|[,.!?]|$)"
)


def _clean_place_candidate(raw_cand):
    tokens = [t for t in re.split(r"\s+", str(raw_cand or "").strip()) if t]
    while tokens and tokens[0].lower() in {
        "the", "a", "an", "my", "our", "some", "best", "good", "nearby",
        "visit", "explore", "see", "reach", "go", "travel", "head", "fly", "drive", "stay",
        "hi", "hello", "hey", "i", "we", "want", "to", "from", "for", "of",
    }:
        tokens.pop(0)
    while tokens and tokens[-1].lower() in {
        "for", "of", "with", "within", "under", "on", "in", "at", "by", "trip", "tour",
        "vacation", "plan", "stays", "hotels", "dining", "today", "tomorrow", "days", "nights", "and", "all",
    }:
        tokens.pop()
    cand = " ".join(tokens).strip()
    if not cand or len(cand) < 3 or cand.lower() in _NON_DEST_TOKENS:
        return None
    if any(t.lower() in {"to", "from", "want", "hi", "hello", "approx", "between", "budget", "traveles", "travelers", "all", "and", "suggest", "show", "everything"} for t in tokens):
        return None
    if all(t.lower() in _NON_DEST_TOKENS for t in tokens):
        return None
    if any(t.lower() in {"days", "day", "nights", "night", "hours", "hour", "weeks", "week", "rupees", "dollars", "bucks", "thousand", "thousands", "lakh", "lakhs", "lac", "lacs", "crore", "friends", "travelers", "traveles", "service", "services", "cabs", "rides", "tabs", "apps", "providers"} for t in tokens):
        return None
    if not re.match(r"^[a-zA-Z\u00C0-\u024F0-9\s.'\-]{3,44}$", cand):
        return None
    if cand.isdigit() or cand[0].isdigit():
        return None
    return canonical_place_name(normalize_location(cand).title())


def _extract_route(text):
    raw = str(text or "")
    low = re.sub(r"^(?:hi|hello|hey|ok|okay)\b[,\s]*", "", raw.lower().strip())
    low = re.sub(r"^(?:i|we)\s+(?:want|would like|need|plan|am planning|are planning)\s+to\s+(?:go|travel|visit|head)\s+", "", low).strip()
    origin = None
    dest = None

    # Tier 0: Tenglish route syntax ("Vizag nunchi Araku ki", "Hyderabad nunchi Goa ki")
    m_te = re.search(r"\b([a-zA-Z\s.'\-]{2,30}?)\s+nunchi\s+([a-zA-Z\s.'\-]{2,34}?)\s+(?:ki|ku|varaku)\b", low)
    if m_te:
        o_te = _clean_place_candidate(m_te.group(1))
        d_te = _clean_place_candidate(m_te.group(2))
        if o_te:
            origin = o_te
        if d_te:
            dest = d_te
        if origin and dest:
            return origin, dest

    # Tier 1: Scan known locations & check immediate preposition ("from <Loc>" vs "to/visit/in/at <Loc>")
    # This handles conversational filler sentences cleanly (e.g. "planning to go for a trip to Goa from Visakhapatnam of a total budget...")
    found_known = []
    occupied_spans = []
    for loc in _known_locations():
        if len(loc) < 3:
            continue
        for m in re.finditer(rf"\b{re.escape(loc.lower())}\b", low):
            s, e = m.span()
            if any(not (e <= os_ or s >= oe_) for os_, oe_ in occupied_spans):
                continue
            occupied_spans.append((s, e))
            prefix = low[max(0, s - 24):s]
            norm_loc = canonical_place_name(normalize_location(loc).title())
            found_known.append((s, prefix, norm_loc))

    sorted_known = sorted(found_known, key=lambda x: x[0])
    for _, prefix, norm_loc in sorted_known:
        if re.search(r"\b(?:from|starting(?:\s+from)?)\s+$", prefix) and not origin:
            origin = norm_loc
        elif re.search(r"\b(?:to|visit|explore|in|around|near|at|towards|for)\s+$", prefix) and not dest:
            dest = norm_loc
        elif not dest:
            dest = norm_loc

    # Handle shorthand "<KnownCityA> to <KnownCityB>" when neither had "from" (e.g. "Bengaluru to Mysore")
    if not origin and len(sorted_known) >= 2:
        _, p0, n0 = sorted_known[0]
        _, p1, n1 = sorted_known[1]
        if not re.search(r"\b(?:to|visit|explore|in|at|from)\s+$", p0) and re.search(r"\bto\s+$", p1):
            origin, dest = n0, n1

    # Check multilingual city names if origin/dest still missing
    if not origin or not dest:
        for native_loc, eng_loc in _MULTILINGUAL_LOCATIONS.items():
            idx = raw.find(native_loc)
            if idx != -1:
                after = raw[idx + len(native_loc):idx + len(native_loc) + 12]
                if ("నుండి" in after or "से" in after) and not origin:
                    origin = eng_loc
                elif not dest:
                    dest = eng_loc

    if origin and dest:
        return origin, dest

    # Tier 2: Strict non-nested clause extraction for unknown towns/villages/areas (no trailing \s* stealing lookahead space)
    _stop_words_inner = (
        r"(?:to|from|for|of|with|within|under|below|above|around|approx|approximately|"
        r"budget|total|duration|during|days|day|nights|night|travelers|travellers|traveles|"
        r"people|friends|family|and|or|so|that|suggest|show|tell|find|book|check|stay|stays|"
        r"hotel|hotels|dining|cab|ride|on|by|\d)"
    )
    place_chunk = rf"([a-zA-Z0-9.'\-]+(?:\s+(?!\b{_stop_words_inner}\b)[a-zA-Z0-9.'\-]+){{0,3}})"
    if not origin:
        m_orig = re.search(rf"\bfrom\s+{place_chunk}{_STOP_LOOKAHEAD}", low)
        if m_orig:
            origin = _clean_place_candidate(m_orig.group(1))

    if not dest:
        for m_dest in re.finditer(rf"\b(?:to|visit|explore|in|around|near|at|towards)\s+{place_chunk}{_STOP_LOOKAHEAD}", low):
            cleaned = _clean_place_candidate(m_dest.group(1))
            if cleaned and cleaned != origin:
                dest = cleaned
                break

    if not dest:
        m_for = re.search(rf"\b(?:plan|trip|stays?|hotels?|dining|weather|cab|ride)\s+for\s+{place_chunk}{_STOP_LOOKAHEAD}", low)
        if m_for:
            cleaned_for = _clean_place_candidate(m_for.group(1))
            if cleaned_for and cleaned_for != origin:
                dest = cleaned_for

    # Tier 3: Shorthand "<Origin> to <Dest>" when neither explicit "from" nor dest matched
    if not origin and not dest:
        m_bare = re.search(rf"(?:^|[,.!?]\s*|\bplan\s+|\btrip\s+)([a-zA-Z][a-zA-Z\s.'\-]{{2,24}}?)\s+to\s+{place_chunk}{_STOP_LOOKAHEAD}", low)
        if m_bare:
            c_o = _clean_place_candidate(m_bare.group(1))
            c_d = _clean_place_candidate(m_bare.group(2))
            if c_o and c_d:
                return c_o, c_d

    return origin, dest


def _extract_ride_structured_fields(raw_text, pickup="", dropoff=""):
    """Extracts travel_date, travel_time, vehicle preference, budget preference, and providers."""
    low = str(raw_text or "").lower()

    travel_date = None
    if re.search(r"\btoday\b", low):
        travel_date = "today"
    elif re.search(r"\btomorrow\b", low):
        travel_date = "tomorrow"
    elif re.search(r"\btonight\b", low):
        travel_date = "tonight"
    else:
        m_dt = re.search(r"\b(\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?|(?:on\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b", low)
        if m_dt:
            travel_date = m_dt.group(1).strip()

    travel_time = None
    m_tm = re.search(r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm))\b", low)
    if m_tm:
        travel_time = m_tm.group(1).strip().lower()
    elif re.search(r"\b(?:right\s+now|immediately|asap)\b", low):
        travel_time = "now"
    elif re.search(r"\b(?:morning|afternoon|evening|night)\b", low):
        m_tm2 = re.search(r"\b(morning|afternoon|evening|night)\b", low)
        if m_tm2:
            travel_time = m_tm2.group(1)

    preferred_vehicle_type = None
    for vtype, kws in (
        ("xl", ("xl", "suv", "innova", "van", "ertiga", "6 seater", "7 seater")),
        ("bike", ("bike", "scooter", "two wheeler", "2 wheeler")),
        ("auto", ("auto", "rickshaw", "tuk tuk")),
        ("cab", ("cab", "cabs", "taxi", "car", "sedan", "hatchback", "mini")),
    ):
        if any(re.search(rf"\b{re.escape(k)}\b", low) for k in kws):
            preferred_vehicle_type = vtype
            break

    budget_preference = "comfort" if any(w in low for w in ("luxury", "premium", "executive", "comfort", "sedan")) else (
        "lowest_price" if any(w in low for w in ("cheapest", "lowest", "cheap", "economical", "budget", "affordable", "feasible")) else "lowest_price"
    )

    mentioned_provs = []
    for p_name, p_kw in (("Uber", "uber"), ("Ola", "ola"), ("Rapido", "rapido"), ("Lyft", "lyft"), ("Bolt", "bolt"), ("Grab", "grab"), ("Gojek", "gojek"), ("DiDi", "didi"), ("Careem", "careem"), ("Kakao T", "kakao")):
        if re.search(rf"\b{re.escape(p_kw)}\b", low):
            mentioned_provs.append(p_name)
    preferred_providers = mentioned_provs if mentioned_provs else ["Uber", "Ola", "Rapido"]

    return {
        "travel_date": travel_date,
        "travel_time": travel_time,
        "preferred_vehicle_type": preferred_vehicle_type,
        "budget_preference": budget_preference,
        "preferred_providers": preferred_providers,
        "explicit_providers": mentioned_provs,
    }


def parse_voice_intent(text, active_plan=None, prefs=None, awaiting_slot=None, stt_confidence=1.0):
    """Extracts user intents, slots, mutations, and navigation requests from raw input."""
    raw = str(text or "").strip()
    norm_text = _normalize_stt_transcript(raw)
    low = norm_text.lower()

    budget = _extract_budget_inr(norm_text)
    days, alt_days = _extract_days(norm_text)
    delta_days = _extract_relative_days(norm_text)
    pax_info = _extract_passenger_details(norm_text, awaiting_slot=awaiting_slot, stt_confidence=stt_confidence)
    travelers = pax_info["passenger_count"]
    origin, dest = _extract_route(norm_text)

    style = None
    for s_key, kws in (
        ("adventure", ("adventure", "trek", "safari", "rafting", "camp", "waterpark", "ట్రెక్", "एडवेंचर")),
        ("nature", ("nature", "hill", "hills", "valley", "forest", "green", "waterfall", "పచ్చ", "प्रकृति")),
        ("temple", ("temple", "devotional", "pilgrim", "darshan", "shrine", "గుడి", "मंदिर")),
        ("beach", ("beach", "coast", "island", "sea", "సముద్ర", "समुद्र", "बीच")),
        ("heritage", ("fort", "palace", "heritage", "museum", "history", "కోట", "किला")),
    ):
        if any(k in low for k in kws):
            style = s_key
            break

    is_confirm = any(re.search(rf"\b{re.escape(w)}\b", low) for w in ("yes", "confirm", "sure", "correct", "right", "go ahead", "ok save", "do it", "yeah", "yep")) or any(w in low for w in ("అవును", "हाँ", "ठीक है"))
    is_cancel = any(re.search(rf"\b{re.escape(w)}\b", low) for w in ("no", "cancel", "never mind", "dont", "don't", "nope")) or any(w in low for w in ("వద్దు", "नहीं"))

    is_resume = any(w in low for w in ("continue", "resume", "unfinished", "last plan", "previous trip", "saved trip", "కొనసాగించు", "पिछला", "अधूरा"))
    is_budget_mod = any(w in low for w in ("reduce", "lower", "cut", "decrease", "cheaper budget", "increase budget", "change budget", "change my travel budget", "recalculate", "overrun", "tagginchu", "penchu", "తగ్గించు", "बजट कम", "कम करो", "सस्ता"))
    is_replace_hotel = any(w in low for w in ("replace", "cheaper hotel", "cheaper stay", "too expensive", "expensive hotel", "swap hotel", "switch hotel"))
    is_tenglish = any(re.search(rf"\b{re.escape(tw)}\b", low) for tw in _TENGLISH_WORDS)
    stay_as_verb = bool(
        re.search(
            r"\b(?:wanna|want\s+to|going\s+to|will|plan\s+to|planning\s+to|like\s+to)\s+stay\b|"
            r"\bstay(?:ing)?\s+(?:for\s+)?(?:\d{1,2}|one|two|three|four|five|six|seven|a\s+couple\s+of|a\s+week)?\s*(?:days?|nights?|in\s+)|"
            r"\b(?:how\s+long|number\s+of\s+days)\b[^.?!]*\bstay\b",
            low,
        )
    )
    has_hotel_noun = any(w in low for w in ("hotel", "hotels", "stays", "resort", "resorts", "room", "rooms", "lodge", "homestay", "hostel", "accommodation", "feasible option to stay", "place to stay", "places to stay", "best stay", "where to stay", "best space", "హోటల్", "होटल"))
    is_hotel = has_hotel_noun or ("stay" in low and not stay_as_verb)
    is_select_hotel = bool(is_hotel and any(w in low for w in ("select", "choose", "pick", "book best", "select cheyyi", "choose cheyyi")))
    is_expense_summary = any(w in low for w in ("expense summary", "show expenses", "spent so far", "my expenses", "remaining balance", "diary summary"))
    is_dining = any(w in low for w in ("dining", "restaurant", "restaurants", "food", "eat", "dishes", "cuisine", "lunch", "dinner", "breakfast", "భోజనం", "భోజన", "తినడానికి", "వంటకాలు", "खाना", "खाने", "भोजन", "व्यंजन", "रेस्टोरेंट"))
    is_ride = any(w in low for w in (
        "ride", "rides", "cab", "cabs", "taxi", "uber", "ola", "rapido", "rapid",
        "auto", "autos", "scooter", "bike", "book a ride", "book a cab", "transport", "transportation",
        "local travel", "local ride", "local transport", "local transit", "local bus",
        "bus", "buses", "train", "trains", "metro", "ferry", "shuttle",
        "how to go", "how to reach", "get from",
        "క్యాబ్", "ఆటో", "బస్సు", "कैब", "टैक्सी", "राइड", "बस", "ट्रेन",
    ))

    # Extract explicit route corrections ("Change the destination to Bangalore Palace", "Change pickup to ...")
    is_ride_dest_update = False
    is_ride_pickup_update = False
    m_chg_dest = re.search(
        r"\b(?:change|update|switch|set|move)\s+(?:the\s+|my\s+)?(?:destination|drop(?:\s*off)?(?:\s+location)?)\s+(?:to|as)\s+([a-zA-Z0-9\s.'\-]{2,44}?)(?=\s+(?:for|with|on|at)\b|[,.!?]|$)",
        low,
    )
    m_chg_pick = re.search(
        r"\b(?:change|update|switch|set|move)\s+(?:the\s+|my\s+)?(?:pickup(?:\s+location)?|origin|start(?:ing)?(?:\s+point)?)\s+(?:to|as)\s+([a-zA-Z0-9\s.'\-]{2,44}?)(?=\s+(?:for|with|on|at|to)\b|[,.!?]|$)",
        low,
    )

    m_named_add_attr = re.search(
        r"\b(?:add|include)\s+(?!\d+\s*(?:day|days|night|nights)\b|more\s+days\b)([a-zA-Z0-9\s.'\-]{3,44}?)(?:\s+to\s+(?:the\s+|my\s+)?(?:itinerary|plan|trip)|$)",
        low,
    )
    named_add_attraction = ""
    if m_named_add_attr and not any(w in m_named_add_attr.group(1) for w in ("trip diary", "diary", "adventure activities", "activity", "activities", "days", "day")):
        named_add_attraction = m_named_add_attr.group(1).strip().title()

    m_named_rem_attr = re.search(
        r"\b(?:remove|drop|skip)\s+(?!destination\b|stop\b|trip\b)([a-zA-Z0-9\s.'\-]{3,44}?)(?:\s+from\s+(?:the\s+|my\s+)?(?:itinerary|plan|trip)|$)",
        low,
    )
    named_remove_attraction = ""
    if m_named_rem_attr and not any(w in m_named_rem_attr.group(1) for w in ("destination", "stop", "city", "trip")):
        named_remove_attraction = m_named_rem_attr.group(1).strip().title()

    is_add_activity = any(w in low for w in ("add ", "include ")) and (bool(style) or bool(named_add_attraction) or any(w in low for w in ("activity", "activities", "spots", "places", "adventure")))
    is_remove_dest = any(w in low for w in ("remove destination", "drop destination", "skip ", "remove ")) and any(w in low for w in ("destination", "stop", "city", "from trip"))
    is_extend = any(w in low for w in ("extend", "add days", "more days", "longer", "shorten")) or bool(days and active_plan and active_plan.get("destination"))
    is_emergency = any(w in low for w in ("rain", "storm", "weather", "atm", "atms", "cash", "delay", "cancel", "emergency", "missed", "backup", "indoor", "వర్షం", "వాతావరణం", "बारिश", "एटीएम", "मौसम"))
    is_weather_reorg = any(w in low for w in ("reorganis", "reorganiz", "rearrange", "reschedule", "rain", "weather")) and bool(active_plan and active_plan.get("destination"))
    is_analytics = any(w in low for w in ("analytics", "insights", "kpi", "statistics", "stats", "dashboard"))
    is_currency = any(w in low for w in ("convert", "currency", "exchange rate", "usd", "eur", "dollar", "euro", "gbp"))
    is_group = any(w in low for w in ("split", "per person", "rooms", "group", "friends", "family"))
    sync_diary = any(w in low for w in ("save to diary", "save to trip diary", "save this trip", "add to diary", "save plan", "sync to diary", "save trip", "trip diary"))
    is_discovery = any(w in low for w in ("discover", "suggest", "compare", "options", "best places", "attractions", "spots", "చూడు", "ప్రదేశాలు", "कहाँ", "सुझाव"))
    is_nav_only = any(w in low for w in ("open hotels", "hotels page", "open trip diary", "open diary", "open dashboard", "open analytics", "go home", "home page", "update page", "apply to page", "locate me"))

    # Extract target currency if converting
    to_currency = "USD"
    for c_code, kws in (("USD", ("usd", "dollar", "$")), ("EUR", ("eur", "euro")), ("GBP", ("gbp", "pound")), ("AED", ("aed", "dirham")), ("SGD", ("sgd",))):
        if any(k in low for k in kws):
            to_currency = c_code
            break

    # Extract pickup & dropoff for point-to-point local rides / buses / trains / worldwide distance checks
    pickup = ""
    dropoff = ""
    ride_city_hint = ""
    m_p2p = re.search(
        r"\b(?:from|between)\s+([a-zA-Z\u00C0-\u024F0-9\s.'\-]{2,48}?)\s+(?:to|and)\s+([a-zA-Z\u00C0-\u024F0-9\s.'\-]{2,56}?)(?=\s+(?:to\s+visit|for|on|by|via|it's|its|not|there\s+are|find|book|\d)\b|[,.!?]|$)",
        low,
    )
    if m_p2p:
        pk_c = re.sub(r"^(?:the|a|an)\s+", "", m_p2p.group(1).strip())
        dp_c = re.sub(r"^(?:the|a|an)\s+", "", m_p2p.group(2).strip())
        m_trail_in = re.match(r"^(.*?)\s+in\s+([a-zA-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F\s.'\-]{2,34})$", dp_c)
        if m_trail_in:
            dp_c = m_trail_in.group(1).strip()
            rc_cand = _clean_place_candidate(m_trail_in.group(2))
            if rc_cand:
                ride_city_hint = rc_cand
        if pk_c not in ("home", "anywhere"):
            pickup = pk_c.title()
        if dp_c not in ("go", "visit", "destination", "stay", "eat"):
            dropoff = dp_c.title()
    if not ride_city_hint:
        m_pre_in = re.search(r"\bin\s+([a-zA-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F\s.'\-]{2,34}?)(?=\s+(?:from|to|for|with|on|by)\b|[,.!?]|$)", low)
        if m_pre_in:
            rc_cand2 = _clean_place_candidate(m_pre_in.group(1))
            if rc_cand2 and rc_cand2.lower() not in ("a cab", "three tabs", "different tabs", "separate tabs", "total"):
                ride_city_hint = rc_cand2
    if m_chg_dest:
        is_ride_dest_update = True
        dropoff = re.sub(r"^(?:the|a|an)\s+", "", m_chg_dest.group(1).strip()).title()
    if m_chg_pick:
        is_ride_pickup_update = True
        pickup = re.sub(r"^(?:the|a|an)\s+", "", m_chg_pick.group(1).strip()).title()
    if not dropoff:
        m_drop = re.search(r"\b(?:cab|ride|taxi|auto|uber|ola|rapido|bus|train)\s+(?:to|for)\s+([a-zA-Z\u00C0-\u024F0-9\s.'\-]{2,40}?)(?=\s+(?:to\s+visit|from|for|on|\d)\b|[,.!?]|$)", low)
        if m_drop:
            cand_drop = re.sub(r"^(?:the|a|an)\s+", "", m_drop.group(1).strip())
            if cand_drop not in ("go", "visit", "destination", "a particular destination"):
                dropoff = cand_drop.title()

    is_distance_query = bool(
        re.search(r"\b(?:distance|how\s+far|travel\s+time|driving\s+time|how\s+long(?:\s+does\s+it\s+take)?)\b", low)
        and not is_hotel and not is_dining and not days and not budget
    )

    # Detect local point-to-point travel anywhere (landmarks OR explicit ride keywords)
    lm_index = _build_landmark_city_index()
    pk_low = pickup.lower()
    dp_low = dropoff.lower()
    pk_lm_city = next((c for lm, c in lm_index if re.search(rf"\b{re.escape(lm)}\b", pk_low)), None) if pk_low else None
    dp_lm_city = next((c for lm, c in lm_index if re.search(rf"\b{re.escape(lm)}\b", dp_low)), None) if dp_low else None
    local_transit_phrasing = bool(
        pickup and dropoff and not days and not budget and not is_distance_query
        and (pk_lm_city or dp_lm_city or any(w in f"{pk_low} {dp_low}" for w in ("planetarium", "temple", "mall", "station", "airport", "palace", "beach", "fort", "hospital", "college", "office")))
    )
    if local_transit_phrasing or is_ride_dest_update or is_ride_pickup_update:
        is_ride = True

    negated_plan = bool(re.search(r"\bnot\s+(?:like\s+|a\s+)?(?:\d{1,2}\s*[-\s]*)?(?:day|days)?\s*(?:trip|vacation|tour|plan)\b", low))
    just_local_hop = bool(re.search(r"\b(?:just\s+want\s+to\s+go|just\s+going|want\s+to\s+visit)\b", low)) and bool(is_ride or not days)
    explicit_plan_words = any(w in low for w in ("plan", "itinerary", "trip", "vacation", "tour", "schedule", "want to go", "going from", "travel from", "what should i do", "ప్రణాళిక", "ట్రిప్", "प्लान", "ट्रिप", "यात्रा"))
    if negated_plan or is_ride or just_local_hop or is_distance_query:
        explicit_plan_words = any(w in low for w in ("plan a trip", "plan my trip", "itinerary", "day itinerary", "schedule", "vacation")) and not negated_plan and not is_distance_query
    is_plan = explicit_plan_words or (bool(days and (budget or dest)) and not (is_hotel or is_dining or is_ride or is_emergency or is_distance_query or negated_plan))

    # Prevent a ride destination name like "Radisson Blue Hotel" or "Taj Resort" from falsely triggering hotel search
    if is_ride and is_hotel:
        explicit_stay_ask = any(w in low for w in ("book a hotel", "book hotel", "find hotel", "search hotel", "hotels in", "best stay", "where to stay", "feasible option to stay", "place to stay"))
        if not explicit_stay_ask and any(hw in f"{pickup} {dropoff}".lower() for hw in ("hotel", "resort", "lodge", "inn", "hostel", "palace")):
            is_hotel = False

    ride_fields = _extract_ride_structured_fields(norm_text, pickup=pickup, dropoff=dropoff)

    return {
        "raw": raw,
        "normalized": norm_text,
        "budget": budget,
        "days": days,
        "alt_days": alt_days,
        "delta_days": delta_days,
        "travelers": travelers,
        "pax_info": pax_info,
        "starting_city": origin,
        "destination": dest,
        "pickup": pickup,
        "dropoff": dropoff,
        "ride_city_hint": ride_city_hint,
        "is_distance_query": is_distance_query,
        "is_ride_dest_update": is_ride_dest_update,
        "is_ride_pickup_update": is_ride_pickup_update,
        "ride_fields": ride_fields,
        "travel_style": style,
        "is_confirm": is_confirm,
        "is_cancel": is_cancel,
        "is_resume": is_resume,
        "is_budget_mod": is_budget_mod,
        "is_replace_hotel": is_replace_hotel,
        "is_hotel": is_hotel,
        "is_select_hotel": is_select_hotel,
        "is_expense_summary": is_expense_summary,
        "is_tenglish": is_tenglish,
        "is_dining": is_dining,
        "is_ride": is_ride,
        "is_add_activity": is_add_activity,
        "named_add_attraction": named_add_attraction,
        "named_remove_attraction": named_remove_attraction,
        "is_remove_dest": is_remove_dest,
        "is_extend": is_extend,
        "is_emergency": is_emergency,
        "is_weather_reorg": is_weather_reorg,
        "is_analytics": is_analytics,
        "is_currency": is_currency,
        "to_currency": to_currency,
        "is_group": is_group,
        "sync_diary": sync_diary,
        "is_discovery": is_discovery,
        "is_nav_only": is_nav_only,
        "is_plan": is_plan,
    }


def _localize_header_note(lang, active_dest, days, budget):
    if lang == "te-IN":
        return f"**తెలుగు కన్సియర్జ్:** {active_dest} • {days} రోజులు • బడ్జెట్ ₹{budget:,}\n\n"
    if lang == "hi-IN":
        return f"**हिन्दी कंसियर्ज:** {active_dest} • {days} दिन • बजट ₹{budget:,}\n\n"
    return ""


def _localize_voice_intro(lang, destination, days, budget, is_over, remaining, under_alt=None):
    if lang == "te-IN":
        if is_over:
            alt_msg = f" బడ్జెట్‌లో సరిపోయే ప్రత్యామ్నాయం {under_alt}." if under_alt else ""
            return f"{destination} కోసం {days} రోజుల అంచనా ఖర్చు బడ్జెట్ {budget:,} రూపాయల కంటే ఎక్కువగా ఉంది.{alt_msg}"
        return f"{destination} కోసం {days} రోజుల ట్రిప్ ప్రణాళిక సిద్ధంగా ఉంది. ఇది మీ {budget:,} రూపాయల బడ్జెట్‌లో సులభంగా సరిపోతుంది."
    if lang == "hi-IN":
        if is_over:
            alt_msg = f" आपके बजट में बेहतर विकल्प {under_alt} है।" if under_alt else ""
            return f"{destination} की {days} दिन की योजना आपके {budget:,} रुपये के बजट से अधिक है।{alt_msg}"
        return f"{destination} के लिए {days} दिन की यात्रा योजना तैयार है। यह आपके {budget:,} रुपये के बजट में फिट है।"
    if is_over:
        alt_msg = f" The closest option within budget is {under_alt}." if under_alt else ""
        return f"Your {days}-day {destination} estimate exceeds ₹{budget:,} by ₹{abs(remaining):,}.{alt_msg} Selecting a lighter stay or adjusting days will bring it in line."
    return f"Your {days}-day {destination} itinerary is ready at an estimated total within your ₹{budget:,} budget, leaving ₹{remaining:,} in reserve."


def _detect_response_language(user_message, requested_lang):
    """Matches language to incoming Telugu/Hindi script, or falls back to selected UI language."""
    msg = str(user_message or "")
    if re.search(r"[\u0C00-\u0C7F]", msg):
        return "te-IN"
    if re.search(r"[\u0900-\u097F]", msg):
        return "hi-IN"
    return normalize_lang(requested_lang)


def _build_dining_bundle(destination, travelers, lang="en-IN"):
    guide = get_destination_master_guide(destination, "", days=2)
    dining = guide.get("dining_cuisine", {})
    dishes = dining.get("must_try_dishes") or []
    streets = dining.get("famous_food_streets") or []

    extra_places = []
    if not dishes and not streets:
        try:
            places, _ = get_tourist_attractions(f"best restaurants in {destination}", limit=5)
            extra_places = [
                {"name": p.get("name"), "rating": p.get("rating", ""), "address": p.get("address", destination)}
                for p in (places or [])[:4] if p.get("name")
            ]
        except Exception:
            extra_places = []

    items = []
    for d in dishes[:3]:
        items.append({
            "name": d.get("name"),
            "meta": f"{d.get('type', 'Local Specialty')} • {d.get('best_at', destination)}",
            "desc": d.get("desc", ""),
        })
    for s in streets[:2]:
        items.append({
            "name": s.get("name"),
            "meta": s.get("landmark", destination),
            "desc": s.get("specialties", "Popular local food hub"),
        })
    for ep in extra_places[:3]:
        r_txt = f"★ {ep['rating']}" if ep.get("rating") else "Local Favorite"
        items.append({
            "name": ep["name"],
            "meta": f"{r_txt} • {ep.get('address', destination)}",
            "desc": f"Suitable dining stop for {travelers} guests.",
        })

    if not items:
        items = [
            {
                "name": f"{destination} Coastal & Regional Thali",
                "meta": f"Family Dining • {destination} City Center",
                "desc": "Look for well-rated family restaurants near Main Road / Railway Station Road for authentic local meals.",
            }
        ]

    if lang == "te-IN":
        lines = [f"**{destination}లో భోజన ఎంపికలు** ({travelers} మంది కోసం):"]
        for it in items[:4]:
            lines.append(f"* **{it['name']}** — {it['meta']}")
        speech = f"{destination}లో భోజనం కోసం మంచి ఎంపికలు: " + ", ".join(it["name"] for it in items[:2]) + "."
    elif lang == "hi-IN":
        lines = [f"**{destination} में भोजन के बेहतरीन विकल्प** ({travelers} लोगों के लिए):"]
        for it in items[:4]:
            lines.append(f"* **{it['name']}** — {it['meta']}")
        speech = f"{destination} में खाने के लिए प्रमुख विकल्प हैं: " + ", ".join(it["name"] for it in items[:2]) + "."
    else:
        lines = [f"**Curated Dining in {destination}** (for {travelers} guests):"]
        for it in items[:4]:
            lines.append(f"* **{it['name']}** — {it['meta']}")
        speech = f"For dining in {destination}, top picks include " + ", ".join(it["name"] for it in items[:2]) + "."

    card = {
        "type": "dining",
        "title": f"Dining Recommendations · {destination}",
        "subtitle": f"Curated for {travelers} guests (verify live table hours locally)",
        "items": items[:4],
    }
    return "\n".join(lines), speech, card


_LANDMARK_CITY_HINTS = {
    "rk beach": "Visakhapatnam",
    "r k beach": "Visakhapatnam",
    "rushikonda": "Visakhapatnam",
    "radisson blu": "Visakhapatnam",
    "radisson blue": "Visakhapatnam",
    "simhachalam": "Visakhapatnam",
    "cmr shopping mall": "Visakhapatnam",
    "cmr central": "Visakhapatnam",
    "cmr mall": "Visakhapatnam",
    "kailasagiri": "Visakhapatnam",
    "bheemili": "Visakhapatnam",
    "jawaharlal nehru planetarium": "Bangalore",
    "iskcon bangalore": "Bangalore",
    "iskcon rajahmundry": "Rajahmundry",
    "iskcon temple rajahmundry": "Rajahmundry",
    "iskcon temple ahmedabad": "Ahmedabad",
    "iskcon temple": "Bangalore",
    "bangalore palace": "Bangalore",
    "bengaluru palace": "Bangalore",
    "lalbagh": "Bangalore",
    "cubbon park": "Bangalore",
    "majestic": "Bangalore",
    "kempegowda": "Bangalore",
    "whitefield": "Bangalore",
    "koramangala": "Bangalore",
    "indiranagar": "Bangalore",
    "charminar": "Hyderabad",
    "golconda": "Hyderabad",
    "hitech city": "Hyderabad",
    "jubilee hills": "Hyderabad",
    "golden temple": "Amritsar",
    "sri harmandir sahib": "Amritsar",
    "jallianwala bagh": "Amritsar",
    "wagah border": "Amritsar",
    "gobindgarh fort": "Amritsar",
    "baga beach": "Goa",
    "calangute": "Goa",
    "chapora fort": "Goa",
    "marina beach": "Chennai",
    "juhu": "Mumbai",
    "marine drive": "Mumbai",
}


_LANDMARK_INDEX_CACHE = None


def _build_landmark_city_index():
    """Builds a landmark -> parent city lookup from all 193+ destinations in data/destinations.csv plus curated hints."""
    global _LANDMARK_INDEX_CACHE
    if _LANDMARK_INDEX_CACHE is not None:
        return _LANDMARK_INDEX_CACHE

    index = dict(_LANDMARK_CITY_HINTS)
    generic_skip = {
        "beach", "temple", "museum", "waterfall", "waterfalls", "lake", "palace",
        "fort", "park", "garden", "gardens", "hill", "market", "island", "zoo",
        "church", "station", "airport", "viewpoint", "view point", "sunset point",
    }
    try:
        df = load_destinations()
        for _, row in df.iterrows():
            dest_name = canonical_place_name(str(row.get("Destination") or "").strip())
            attrs = str(row.get("Attractions") or "")
            if not dest_name or not attrs:
                continue
            for raw_spot in attrs.split(","):
                spot = re.sub(r"\([^)]*\)", "", raw_spot).strip().lower()
                if len(spot) >= 5 and spot not in generic_skip and spot not in index:
                    index[spot] = dest_name
    except Exception:
        pass

    _LANDMARK_INDEX_CACHE = sorted(index.items(), key=lambda kv: len(kv[0]), reverse=True)
    return _LANDMARK_INDEX_CACHE


def _resolve_ride_city(parsed, active, page_ctx, allow_session_fallback=True):
    """Resolves city/region context for cab & route requests across every town/district/city/country worldwide."""
    generic_spots = {"planetarium", "airport", "railway station", "bus stand", "central mall", "old town", "city center", "shopping mall", "train station"}
    if parsed.get("ride_city_hint") and parsed["ride_city_hint"].lower() not in generic_spots:
        return parsed["ride_city_hint"]

    known = _known_locations()
    known_set = {k.lower() for k in known}
    p_low = f"{parsed.get('pickup', '')} {parsed.get('dropoff', '')}".lower()
    for loc in known:
        if len(loc) >= 3 and re.search(rf"\b{re.escape(loc.lower())}\b", p_low):
            return canonical_place_name(normalize_location(loc).title())
    for lm, city in _build_landmark_city_index():
        if re.search(rf"\b{re.escape(lm)}\b", p_low):
            return city

    dest_cand = parsed.get("destination") or ""
    if dest_cand and dest_cand.lower() not in generic_spots and dest_cand.lower() != (parsed.get("dropoff") or "").lower():
        return dest_cand

    if parsed.get("starting_city") and parsed["starting_city"].lower() in known_set:
        return parsed["starting_city"]

    if parsed.get("pickup") and parsed.get("dropoff"):
        return dest_cand if (dest_cand and dest_cand.lower() not in generic_spots) else ""

    if allow_session_fallback:
        if active.get("destination") and str(active["destination"]).lower() != "all":
            return active["destination"]
        if page_ctx.get("destination") and str(page_ctx["destination"]).lower() != "all":
            return canonical_place_name(str(page_ctx["destination"]))
        if page_ctx.get("starting_city"):
            return canonical_place_name(str(page_ctx["starting_city"]))
    if dest_cand.lower() in generic_spots:
        return "all"
    return dest_cand or "all"


def _ride_seat_capacity(ride):
    """Returns realistic passenger capacity from explicit features text or vehicle type/category."""
    feats = str(ride.get("features", ""))
    m_seats = re.search(r"\b(\d+)\s*Seats?\b", feats, re.I)
    if m_seats:
        return max(1, int(m_seats.group(1)))
    rtype = str(ride.get("type", "")).lower()
    rcat = str(ride.get("category", "")).lower()
    if "bike" in rtype or rcat == "bike":
        return 1
    if "auto" in rtype or rcat == "auto":
        return 3
    if "xl" in rtype or "suv" in rtype or "van" in rtype or rcat == "xl":
        return 6
    return 4


def _build_ride_bundle(
    destination,
    travelers,
    pickup="",
    dropoff="",
    lang="en-IN",
    raw_text="",
    preferred_providers=None,
    preferred_vehicle_type=None,
    budget_preference="lowest_price",
    explicit_providers=None,
):
    clean_dest = "" if str(destination or "").strip().lower() in ("india", "local area", "all", "worldwide", "") else str(destination).strip()
    pk = pickup or ("" if not clean_dest else f"{clean_dest} City Center / Hotel")
    dp = dropoff or ("" if not clean_dest else f"{clean_dest} Sightseeing")
    if clean_dest.lower() == "bangalore" and pk.strip().lower() == "planetarium":
        pk = "Jawaharlal Nehru Planetarium"
    rides_info = generate_ride_options(clean_dest, pickup=pk or "Current Location", dropoff=dp or None)
    all_rides = rides_info.get("rides", [])
    dist_verified = bool(rides_info.get("distance_verified"))
    dist_km = rides_info.get("distance_km")
    dur_mins = rides_info.get("duration_mins")
    route_source = rides_info.get("route_source") or "unverified"
    is_india_market = rides_info.get("country_name") == "India"
    low_raw = str(raw_text or "").lower()
    asks_cab = (
        (preferred_vehicle_type == "cab")
        or (any(w in low_raw for w in ("cab", "cabs", "taxi", "car", "sedan")) and not any(w in low_raw for w in ("auto", "bike", "scooter", "ride", "rides")))
    )
    if explicit_providers:
        allowed_provs = {p.lower() for p in explicit_providers}
    elif is_india_market and preferred_providers:
        allowed_provs = {p.lower() for p in preferred_providers}
    else:
        allowed_provs = set()

    # Group-aware fleet & capacity calculation for ANY member count (1..100+)
    # Never display guessed/hardcoded rupee fare quotes that diverge from live surge pricing in Rapido/Ola/Uber
    enriched_pool = []
    for r in all_rides:
        if allowed_provs and str(r.get("provider", "")).lower() not in allowed_provs:
            continue
        cap = _ride_seat_capacity(r)
        if travelers >= 2 and cap == 1:
            continue
        if travelers == 4 and cap < 4:
            continue
        if asks_cab and cap < 4:
            continue
        if preferred_vehicle_type == "xl" and cap < 6 and travelers <= 6:
            continue
        units = max(1, math.ceil(travelers / cap))
        unit_inr = int(r.get("price_inr") or 0)
        total_inr = unit_inr * units
        item_copy = dict(r)
        item_copy["_units"] = units
        item_copy["_cap"] = cap
        item_copy["_total_inr"] = total_inr
        item_copy["_disp_type"] = r.get("type") if units == 1 else f"{units}× {r.get('type')}"
        item_copy["_disp_price"] = f"{cap * units} Seats Total · Check Live Fare" if units > 1 else f"{cap}-Seat · Check Live Fare"
        enriched_pool.append(item_copy)

    if not enriched_pool and all_rides:
        for r in all_rides:
            cap = _ride_seat_capacity(r)
            if travelers >= 2 and cap == 1:
                continue
            if travelers == 4 and cap < 4:
                continue
            units = max(1, math.ceil(travelers / cap))
            unit_inr = int(r.get("price_inr") or 0)
            total_inr = unit_inr * units
            item_copy = dict(r)
            item_copy["_units"] = units
            item_copy["_cap"] = cap
            item_copy["_total_inr"] = total_inr
            item_copy["_disp_type"] = r.get("type") if units == 1 else f"{units}× {r.get('type')}"
            item_copy["_disp_price"] = f"{cap * units} Seats Total · Check Live Fare" if units > 1 else f"{cap}-Seat · Check Live Fare"
            enriched_pool.append(item_copy)

    if budget_preference == "comfort":
        enriched_pool.sort(key=lambda x: (-x["_cap"], x["_total_inr"]))
    else:
        enriched_pool.sort(key=lambda x: x["_total_inr"])

    # Pick best cost-effective tier per distinct provider first (so all 3 local providers appear cleanly), plus 1 XL option for 5-6 pax
    picks = []
    seen_providers = set()
    for r in enriched_pool:
        prov_key = str(r.get("provider", "")).lower()
        if prov_key not in seen_providers:
            seen_providers.add(prov_key)
            picks.append(r)
    if 5 <= travelers <= 6:
        single_xl = next((r for r in enriched_pool if r["_units"] == 1 and r["_cap"] >= travelers and r not in picks), None)
        if single_xl:
            picks.append(single_xl)
    picks.sort(key=lambda x: x["_total_inr"])
    extra_variants = [r for r in enriched_pool if r not in picks]
    picks = (picks + extra_variants)[:4]

    # Check if this is a local landmark hop vs an inter-city bus/train corridor
    landmark_words = ("beach", "fort", "temple", "palace", "mall", "park", "lake", "falls", "museum", "church", "station", "airport", "market", "road", "hill", "cliff")
    is_local_hop = any(w in f"{pk} {dp}".lower() for w in landmark_words) or (dist_verified and dist_km is not None and dist_km <= 30) or (pickup and dropoff and (get_distance(pickup, dropoff) or 0) <= 30)

    transit_items = []
    for idx, r in enumerate(picks):
        transit_items.append({
            "provider": r.get("provider"),
            "vehicle": r.get("_disp_type") or r.get("type"),
            "price": r.get("_disp_price") or "Check Live Fare",
            "eta": r.get("eta"),
            "features": r.get("features"),
            "book_url": r.get("book_url") or rides_info.get("google_maps_url"),
            "is_lowest": idx == 0,
            "badge": "Most Feasible Tier" if idx == 0 else "",
        })

    transit_note = ""
    if not is_local_hop and pickup and dropoff:
        try:
            buses = get_verified_bus_options(pickup, dropoff) or []
            for b in buses[:2]:
                transit_items.append({
                    "provider": b.get("operator", "State RTC"),
                    "vehicle": b.get("bus_type", "Bus"),
                    "price": f"₹{b.get('price', 0)}",
                    "eta": f"{b.get('start_time', '')} ({b.get('duration', '')})",
                    "features": f"{b.get('boarding_point', pickup)} → {b.get('dropping_point', dropoff)}",
                    "book_url": b.get("booking_url") or "https://www.redbus.in/",
                })
        except Exception:
            pass
        try:
            trains = get_train_options(pickup, dropoff) or []
            for t in trains[:2]:
                transit_items.append({
                    "provider": "Indian Railways",
                    "vehicle": t.get("name", "Express Train"),
                    "price": f"₹{t.get('price', 0)}",
                    "eta": f"{t.get('start_time', '')} → {t.get('end_time', '')}",
                    "features": t.get("class_type", "Rail"),
                    "book_url": t.get("booking_url") or "https://www.irctc.co.in/nget/train-search",
                })
        except Exception:
            pass
    else:
        transit_items.append({
            "provider": "Local City / State Bus",
            "vehicle": "Shuttle / Bus",
            "price": "Check Stop / Google Maps",
            "eta": "Regular local buses along main road",
            "features": f"Local road corridor ({pk} → {dp}); live route & stops on Google Maps",
            "book_url": rides_info.get("google_maps_url"),
        })
        if dist_verified and dist_km is not None:
            if route_source == "google_routes":
                transit_note = f"Live Google Maps route: **{dist_km} km** (~**{dur_mins} mins** in current traffic). Live fares vary by surge — tap any app below or **Open All Cabs** to see real-time prices."
            elif route_source.startswith("google_places"):
                transit_note = f"Google Maps pins verified: **{dist_km} km** by road (~**{dur_mins} mins** typical city traffic — tap **Route on Maps** for live Google traffic ETA). Tap any app below or **Open All Cabs** for live fares."
            else:
                transit_note = f"Road distance is **{dist_km} km** (~**{dur_mins} mins** est. via OpenStreetMap — tap **Route on Maps** for live Google traffic ETA). Live fares vary by surge & traffic."
        else:
            transit_note = "Tap **Route on Maps** below for exact Google distance & live traffic time, and **Open All Cabs** to check real-time fares in **Rapido, Ola, and Uber**."

    top = picks[0] if picks else {}
    top_veh = (top.get("_disp_type") or top.get("type", "Cab")) if top else "Cab"
    compare_names = ", ".join(
        f"{r.get('provider')} {r.get('_disp_type') or r.get('type')}"
        for r in picks[:3]
    )
    route_title_txt = f"{pk} → {dp}" if (pk and dp) else (f"{destination} Local Cabs" if destination.lower() not in ("india", "all", "") else "Local Cab Services")
    compare_urls = []
    launch_tabs = []
    seen_tab_provs = set()
    for r in all_rides:
        p_name = str(r.get("provider") or "").strip()
        u = r.get("book_url")
        if p_name and u and p_name.lower() not in seen_tab_provs and (not allowed_provs or p_name.lower() in allowed_provs):
            seen_tab_provs.add(p_name.lower())
            launch_tabs.append({"provider": p_name, "url": u})
            compare_urls.append(u)
            if len(launch_tabs) >= 3:
                break
    if not compare_urls:
        for r in picks:
            u = r.get("book_url")
            if u and u not in compare_urls:
                compare_urls.append(u)
                launch_tabs.append({"provider": r.get("provider") or "Ride", "url": u})

    if dist_verified and dist_km is not None:
        src_tag = "Google live traffic" if route_source == "google_routes" else ("Google pins + road route" if route_source.startswith("google_places") else "OSM road est.")
        dist_label = f"{dist_km} km, ~{dur_mins} mins ({src_tag})"
    else:
        dist_label = "check exact distance on Maps"

    if lang == "te-IN":
        lines = [f"**{route_title_txt} స్థానిక ప్రయాణ ఎంపికలు** ({dist_label} • {travelers} మంది కోసం):"]
        for r in transit_items[:4]:
            tag = " [అత్యంత అనువైనది]" if r.get("is_lowest") else ""
            lines.append(f"* **{r['provider']} {r['vehicle']}**{tag} — {r['price']} ({r['eta']})")
        lines.append("లైవ్ ఛార్జీలు ట్రాఫిక్ & డిమాండ్‌ను బట్టి మారుతాయి — ఖచ్చితమైన ధర మరియు లైవ్ ట్రాఫిక్ కోసం క్రింది Maps/యాప్ బటన్ నొక్కండి.")
        if dist_verified and dist_km is not None and pk and dp:
            g_note = "గూగుల్ లైవ్ ట్రాఫిక్ ప్రకారం" if route_source == "google_routes" else "గూగుల్ పిన్‌ల ఆధారంగా రోడ్డు మార్గంలో"
            d_sp = f"{pk} నుండి {dp}కు {g_note} దూరం సుమారు {dist_km} కిలోమీటర్లు, ప్రయాణ సమయం సుమారు {dur_mins} నిమిషాలు. "
        else:
            d_sp = "స్థానిక క్యాబ్ సేవలు సిద్ధంగా ఉన్నాయి. "
        speech = d_sp + f"{travelers} మందికి {top.get('provider', 'Rapido')} {top_veh} అత్యంత అనువైన ఎంపిక. లైవ్ ధరను యాప్‌లో చూడండి."
    elif lang == "hi-IN":
        lines = [f"**{route_title_txt} लोकल यात्रा विकल्प** ({dist_label} • {travelers} यात्रियों के लिए):"]
        for r in transit_items[:4]:
            tag = " [सबसे उपयुक्त]" if r.get("is_lowest") else ""
            lines.append(f"* **{r['provider']} {r['vehicle']}**{tag} — {r['price']} ({r['eta']})")
        lines.append("लाइव किराया और रियल-टाइम ट्रैफ़िक देखने के लिए नीचे Maps या ऐप लिंक खोलें।")
        if dist_verified and dist_km is not None and pk and dp:
            g_note = "गूगल लाइव ट्रैफ़िक के अनुसार" if route_source == "google_routes" else "गूगल पिन के अनुसार सड़क मार्ग से"
            d_sp = f"{pk} से {dp} की {g_note} दूरी लगभग {dist_km} किलोमीटर और समय करीब {dur_mins} मिनट है। "
        else:
            d_sp = "लोकल कैब सेवाएं तैयार हैं। "
        speech = d_sp + f"{travelers} यात्रियों के लिए {top.get('provider', 'Rapido')} {top_veh} सबसे किफायती और उपयुक्त विकल्प है। लाइव किराया ऐप में जांचें।"
    else:
        if travelers == 1:
            fit_reason = "solo-ready lowest tier (1-seat bike, auto & cabs all available)"
        elif travelers <= 3:
            fit_reason = f"sized for {travelers} members (1-seat bikes excluded; 3-seat autos & cabs fit)"
        elif travelers == 4:
            fit_reason = "4-seat cabs only (1-seat bikes & 3-seat autos cannot fit 4 members)"
        elif travelers <= 6:
            fit_reason = f"sized for {travelers} members (multi-auto/cab fleet or 1 single 6-seat XL SUV)"
        else:
            fit_reason = f"multi-vehicle group sizing for all {travelers} members"
        lines = [f"**Local Travel & Rides: {route_title_txt}** ({dist_label} • {travelers} traveler{'s' if travelers > 1 else ''}):"]
        for r in transit_items[:5]:
            prefix = "Lowest Feasible Tier — " if r.get("is_lowest") else ""
            lines.append(f"* **{prefix}{r['provider']} {r['vehicle']}** — {r['price']} ({r['eta']})")
        if top:
            lines.append(f"**Most Feasible Recommendation ({route_title_txt}):** **{top.get('provider')} {top_veh}** — {fit_reason}. Available to compare live across {compare_names}.")
        if transit_note:
            lines.append(transit_note)
        if dist_verified and dist_km is not None and pk and dp:
            if route_source == "google_routes":
                dist_speech = f"Google Maps live traffic shows {dist_km} kilometers by road, around {dur_mins} minutes. "
            elif route_source.startswith("google_places"):
                dist_speech = f"Using Google-verified locations, the road distance is {dist_km} kilometers, roughly {dur_mins} minutes in city traffic — tap Route on Maps for live Google traffic. "
            else:
                dist_speech = f"The estimated road distance is {dist_km} kilometers, roughly {dur_mins} minutes — check Route on Maps for live Google traffic. "
        else:
            dist_speech = ""
        top_eta = top.get("eta", "a few minutes")
        suit_count = len([r for r in transit_items if r.get("provider") != "Local City / State Bus"])
        provider_names = ", ".join(t["provider"] for t in launch_tabs) or compare_names
        if pk and dp:
            speech = (
                f"Got it. {travelers} passenger{'s' if travelers > 1 else ''}. "
                f"Checking suitable rides from {pk} to {dp}. {dist_speech}"
                f"I found {suit_count} suitable option{'s' if suit_count != 1 else ''} with enough capacity across {provider_names}. "
                f"{top.get('provider', 'Rapido')} {top_veh} (around {top_eta} pickup) is the most feasible tier. "
                f"Live pricing isn't available through an automated quote here, so tap the card buttons to check the exact live fare in the apps."
            )
        else:
            speech = (
                f"Opening local cab services across {provider_names}. "
                f"You can switch between all three tabs or tap the quick buttons on the card anytime."
            )

    card_sub = (
        f"{dist_km} km · ~{dur_mins} mins ({'Google Live' if route_source == 'google_routes' else ('Google Pins' if route_source.startswith('google_places') else 'OSM Est.')}) · {travelers} member{'s' if travelers > 1 else ''} ({destination})"
        if (dist_verified and dist_km is not None and pk and dp)
        else (f"{travelers} member{'s' if travelers > 1 else ''} ({destination}) · Live apps ready in separate tabs"
              if pk and dp else "Rapido · Uber · Ola — Open all 3 local ride apps directly")
    )
    card = {
        "type": "rides",
        "title": f"Local Travel · {route_title_txt}",
        "subtitle": card_sub,
        "distance_km": dist_km,
        "duration_mins": dur_mins,
        "distance_verified": dist_verified,
        "route_source": route_source,
        "items": transit_items[:5],
        "launch_tabs": launch_tabs[:3],
        "lowest_pick": {
            "provider": top.get("provider"),
            "vehicle": top_veh,
            "price": "Check Live Fare",
            "book_url": top.get("book_url") or rides_info.get("google_maps_url"),
        } if top else None,
        "compare_urls": compare_urls[:3],
        "maps_url": rides_info.get("google_maps_url"),
    }
    return "\n".join(lines), speech, card


def orchestrate_voice_turn(user_message, language="en-IN", session_id="default", page_context=None, memory_path=None, stt_confidence=1.0):
    """
    Concierge Agentic Orchestrator:
    1. Handles pending confirmations & clarifying follow-ups cleanly.
    2. Merges new slots with active session memory, structured ride_state & current page context.
    3. Executes real TripTics tools + dynamic trip mutations and verifies results.
    4. Returns concise concierge prose, localized voice speech, structured extraction/cards, and `client_action`.
    """
    lang = _detect_response_language(user_message, language)
    mem = load_memory(session_id=session_id, memory_path=memory_path)
    prefs = mem.get("preferences", {})
    active = mem.get("active_plan") or {}
    ride_state = mem.get("ride_state") or {}
    pending_conf = mem.get("pending_confirmation")
    pending_q = mem.get("pending_question")
    page_ctx = page_context if isinstance(page_context, dict) else {}
    awaiting_slot = (pending_q or {}).get("awaiting_slot")

    parsed = parse_voice_intent(
        user_message,
        active_plan=active,
        prefs=prefs,
        awaiting_slot=awaiting_slot,
        stt_confidence=stt_confidence,
    )
    try:
        from utils.location_autocomplete import resolve_canonical_place
        if parsed.get("destination"):
            parsed["destination"] = resolve_canonical_place(parsed["destination"])
        if parsed.get("starting_city"):
            parsed["starting_city"] = resolve_canonical_place(parsed["starting_city"])
    except Exception:
        pass
    raw_clean = parsed["raw"]
    low_raw = parsed["normalized"].lower()
    pax_info = parsed["pax_info"]

    # Track whether user answered or corrected an active ride session
    if pending_q and pending_q.get("pending_intent") == "ride":
        if not parsed["is_hotel"] and not parsed["is_dining"] and not parsed["is_plan"]:
            parsed["is_ride"] = True
    if ride_state and ride_state.get("pickup_location") and not parsed["is_plan"] and not parsed["is_hotel"] and not parsed["is_dining"] and not parsed["is_budget_mod"] and not parsed["is_emergency"]:
        if pax_info["is_correction"] or parsed["is_ride_dest_update"] or parsed["is_ride_pickup_update"] or any(w in low_raw for w in ("cheapest", "lowest", "available option", "best option", "compare", "book", "open")):
            parsed["is_ride"] = True

    # ── 1. Handle Pending Confirmation Gate (e.g., Trip Diary OR Low-Confidence Passenger Count) ──
    if pending_conf and (parsed["is_confirm"] or parsed["is_cancel"] or pax_info["is_correction"]):
        if pending_conf.get("action") == "confirm_passenger_count":
            if parsed["is_confirm"]:
                confirmed_cnt = int(pending_conf.get("passenger_count") or 2)
                set_session_fields({"pending_confirmation": None, "pending_question": None}, session_id=session_id, memory_path=memory_path)
                ride_state = update_ride_state({"passenger_count": confirmed_cnt, "passenger_confirmed": True}, session_id=session_id, memory_path=memory_path)
                parsed["is_ride"] = True
                parsed["travelers"] = confirmed_cnt
                pax_info["needs_confirm"] = False
            elif pax_info["passenger_count"] or parsed["is_cancel"]:
                set_session_fields({"pending_confirmation": None}, session_id=session_id, memory_path=memory_path)
                if not pax_info["passenger_count"]:
                    q_txt = "No problem. How many passengers will be travelling in total?"
                    set_session_fields({"pending_question": {"pending_intent": "ride", "awaiting_slot": "passenger_count"}}, session_id=session_id, memory_path=memory_path)
                    append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
                    append_turn("assistant", q_txt, lang=lang, agents_used=["Concierge"], session_id=session_id, memory_path=memory_path)
                    return {
                        "success": True, "language": lang, "reply": q_txt, "speech_text": q_txt,
                        "agents_used": ["Concierge"], "tasks": [{"agent": "Concierge", "step": "Re-asking passenger count", "status": "done"}],
                        "cards": [], "active_plan": active or None, "ride_state": ride_state or None,
                        "structured_extraction": ride_state or {}, "preferences": prefs,
                        "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
                    }
        elif parsed["is_confirm"] or parsed["is_cancel"]:
            set_session_fields({"pending_confirmation": None}, session_id=session_id, memory_path=memory_path)
            if parsed["is_cancel"]:
                msg = "Understood — I kept your current plan as-is without modifying your Trip Diary."
                append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
                append_turn("assistant", msg, lang=lang, agents_used=["Concierge"], session_id=session_id, memory_path=memory_path)
                return {
                    "success": True, "language": lang, "reply": msg, "speech_text": msg,
                    "agents_used": ["Concierge"], "tasks": [{"agent": "Concierge", "step": "Cancelled pending action", "status": "done"}],
                    "cards": [], "active_plan": active or None, "preferences": prefs,
                    "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
                }
            if pending_conf.get("action") == "apply_trip_rescue":
                from utils.agents.trip_rescue import apply_trip_rescue
                from utils.agents.tool_registry import _build_cards_from_tool_result
                prop = pending_conf.get("proposal")
                applied = apply_trip_rescue(prop, session_id=session_id, memory_path=memory_path)
                if not applied.get("success"):
                    msg = applied.get("error") or "Could not apply Trip Rescue."
                    return {"success": False, "language": lang, "reply": msg, "speech_text": msg, "agents_used": ["TripRescue"], "tasks": [], "cards": []}
                h_after = applied.get("health") or {}
                prot = applied.get("protected_attractions") or []
                msg = (
                    f"Applied Trip Rescue for **{active.get('destination', 'your trip')}**! "
                    f"Revised projected total is **₹{int(round(applied.get('revised_estimated_cost') or 0)):,}** "
                    f"(Savings: **₹{int(round(applied.get('estimated_savings') or 0)):,}**, "
                    f"Trip Health: **{h_after.get('status', 'GREEN')}**)."
                    + (f" Protected must-visit spots preserved: **{', '.join(prot)}**." if prot else "")
                )
                cards = _build_cards_from_tool_result("get_trip_health", {}, {"success": True, "health": h_after}, applied.get("active_plan"))
                append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
                append_turn("assistant", msg, lang=lang, agents_used=["TripRescue"], cards=cards, session_id=session_id, memory_path=memory_path)
                return {
                    "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
                    "agents_used": ["TripRescue"], "executed_tools": ["optimize_trip"],
                    "tasks": [{"agent": "TripRescue", "step": "Applied confirmed Trip Rescue optimization", "status": "done"}],
                    "cards": cards, "active_plan": applied.get("active_plan"), "health": h_after,
                    "preferences": prefs, "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
                }

            if pending_conf.get("action") == "save_diary":
                p_args = pending_conf.get("params", {})
                saved_res = save_plan_to_diary_verified(
                    p_args.get("starting_city", "Hyderabad"),
                    p_args.get("destination", "Araku"),
                    p_args.get("days", 3),
                    p_args.get("travelers", 2),
                    p_args.get("budget", 20000),
                )
                tid = saved_res["trip_id"]
                if active:
                    active["diary_trip_id"] = tid
                    save_active_plan(active, session_id=session_id, memory_path=memory_path)
                msg = f"Saved and verified in your **Trip Diary** (`{tid}`) for **{p_args.get('destination')}** ({p_args.get('days')} days, {p_args.get('travelers')} travelers)."
                cards = [{"type": "links", "title": "Trip Diary Updated", "links": [{"label": "Open Trip Diary", "url": f"/trip-diary?trip_id={tid}"}]}]
                append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
                append_turn("assistant", msg, lang=lang, agents_used=["TripDiaryVerifier"], session_id=session_id, memory_path=memory_path)
                return {
                    "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
                    "agents_used": ["TripDiaryVerifier"],
                    "tasks": [{"agent": "TripDiaryVerifier", "step": f"Verified diary entry {tid}", "status": "done"}],
                    "cards": cards, "active_plan": active or None, "preferences": prefs,
                    "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
                }

    # ── 2. Explicit Resume Last Unfinished Plan ──
    if parsed["is_resume"] and not parsed["destination"] and not parsed["budget"]:
        resumed = resume_saved_plan(session_id=session_id, memory_path=memory_path)
        if resumed:
            active = resumed
        elif not active:
            msg = {
                "en-IN": "You do not have a saved trip yet. Tell me where you would like to go—for example: \"Visakhapatnam to Kakinada for 2 days with 3 friends\".",
                "te-IN": "ఇంకా సేవ్ చేసిన ట్రిప్ లేదు. ఉదాహరణకు \"విశాఖపట్నం నుండి కాకినాడ 2 రోజులు\" అని చెప్పండి.",
                "hi-IN": "अभी कोई सेव किया गया ट्रिप नहीं है। बोलें: \"विशाखापत्तनम से काकीनाडा 2 दिन के लिए\"।",
            }[lang]
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", msg, lang=lang, agents_used=["TravelMemory"], session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
                "agents_used": ["TravelMemory"], "tasks": [{"agent": "TravelMemory", "step": "Checked saved plans", "status": "done"}],
                "cards": [], "active_plan": None, "preferences": prefs,
                "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }

    # ── 2B. Fast Action Routing for Lock Attraction, Expenses, Trip Health & Trip Rescue ──
    from utils.agents.tool_registry import execute_registered_tool, _build_cards_from_tool_result

    # Expense recording ("I spent 3000 rupees", "I spent 800 rupees on food today", "Add 500 for food")
    m_spent = re.search(
        r"\b(?:spent|spend|paid|add\s+expense|record\s+expense|kharchu)\b[^0-9]{0,28}(?:₹|rs\.?|inr)?\s*(\d[\d,]{1,7})\b",
        low_raw,
    ) or re.search(
        r"(?:₹|rs\.?|inr)\s*(\d[\d,]{1,7})\s*(?:spent|spend|for\s+food|for\s+cab|on\s+food|on\s+transport|expense)",
        low_raw,
    )
    if m_spent and not any(w in low_raw for w in ("plan", "trip", "budget", "destination")):
        amt = float(m_spent.group(1).replace(",", ""))
        cat = "misc"
        title = "Unexpected Travel Expense" if "unexpected" in low_raw else "Travel Expense"
        if any(w in low_raw for w in ("food", "lunch", "dinner", "breakfast", "tiffin", "meal", "coffee", "chai")):
            cat, title = "food", "Food & Dining"
        elif any(w in low_raw for w in ("cab", "auto", "taxi", "bus", "train", "uber", "ola", "rapido", "transport", "fuel")):
            cat, title = "transport", "Local Transport"
        elif any(w in low_raw for w in ("hotel", "stay", "room", "lodge")):
            cat, title = "stay_lounge", "Accommodation Expense"
        res_exp = execute_registered_tool("record_expense", {"amount": amt, "title": title, "category": cat}, session_id=session_id, memory_path=memory_path)
        if res_exp.get("success"):
            h = res_exp.get("health") or {}
            cards = _build_cards_from_tool_result("record_expense", {"amount": amt, "title": title}, res_exp, active)
            msg = (
                f"Recorded **₹{int(round(amt)):,}** for **{title}** in your Trip Diary. "
                f"Actual spend is now **₹{int(round(h.get('actual_expenses', amt))):,}**, "
                f"projected total is **₹{int(round(h.get('projected_total_expenditure', amt))):,}** "
                f"vs ₹{int(round(h.get('total_budget', 15000))):,} budget — **Trip Health: {h.get('status', 'ORANGE')}**."
            )
            if h.get("rescue_recommended"):
                msg += " Your trip exceeds budget; say **Optimize my trip** to run Trip Rescue."
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", msg, lang=lang, agents_used=["TripHealthMonitor"], cards=cards, session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
                "agents_used": ["TripHealthMonitor"], "executed_tools": ["record_expense"],
                "tasks": [{"agent": "TripHealthMonitor", "step": f"Logged ₹{int(amt):,} & checked budget health ({h.get('status')})", "status": "done"}],
                "cards": cards, "active_plan": load_memory(session_id, memory_path).get("active_plan"), "health": h,
                "preferences": prefs, "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }

    # Add & Lock Attraction ("Add Borra Caves and don't remove it", "Lock Borra Caves")
    is_lock_cmd = any(w in low_raw for w in ("don't remove", "dont remove", "do not remove", "lock ", "keep ", "protect ", "must visit", "must-visit"))
    is_rescue_cmd = any(w in low_raw for w in ("optimize my trip", "optimize trip", "trip rescue", "rescue my trip", "save my budget", "fit in budget"))
    if is_rescue_cmd:
        prot_list = []
        m_prot = re.search(r"(?:without removing|keep|protect(?:ing)?|don't remove)\s+([a-zA-Z0-9\s.'\-]{3,45}?)(?:$|[,.;])", low_raw)
        if m_prot:
            prot_name = re.sub(r"^(?:the|my)\s+", "", m_prot.group(1).strip()).title()
            if prot_name:
                prot_list.append(prot_name)
                if active.get("destination"):
                    execute_registered_tool("lock_attraction", {"attraction_name": prot_name}, session_id=session_id, memory_path=memory_path)
        res_opt = execute_registered_tool("optimize_trip", {"protected_attractions": prot_list}, session_id=session_id, memory_path=memory_path)
        if res_opt.get("success"):
            prop = res_opt.get("proposal") or {}
            msg = prop.get("summary") or "Trip Rescue proposal ready."
            msg += "\n\nSay **Yes, confirm** or click **Apply Trip Rescue** to apply these updates."
            cards = _build_cards_from_tool_result("optimize_trip", {}, res_opt, active)
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", msg, lang=lang, agents_used=["TripRescue"], cards=cards, session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
                "agents_used": ["TripRescue"], "executed_tools": ["optimize_trip"],
                "tasks": [{"agent": "TripRescue", "step": "Calculated verified Trip Rescue alternatives", "status": "done"}],
                "cards": cards, "active_plan": load_memory(session_id, memory_path).get("active_plan"),
                "preferences": prefs, "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }

    if (is_lock_cmd or parsed["named_add_attraction"]) and active.get("destination") and not parsed["is_plan"]:
        target_attr = parsed["named_add_attraction"]
        if not target_attr:
            m_attr_lock = re.search(r"(?:don't remove|dont remove|do not remove|lock|keep|protect|add)\s+([a-zA-Z0-9\s.'\-]{3,45}?)(?:\s+(?:and|on|to)\b|[,.!?]|$)", low_raw)
            if m_attr_lock:
                target_attr = re.sub(r"^(?:the|my)\s+", "", m_attr_lock.group(1).strip()).title()
        if target_attr and target_attr.lower() not in ("it", "this", "trip", "plan"):
            target_attr = re.sub(r"\s+(?:And|To|On|Day\s*\d+)$", "", target_attr, flags=re.I).strip()
            t_res = execute_registered_tool("add_attraction", {"attraction_name": target_attr, "lock": is_lock_cmd}, session_id=session_id, memory_path=memory_path)
            if t_res.get("success"):
                msg = t_res.get("what_changed") or f"Updated {target_attr} in your itinerary."
                cards = _build_cards_from_tool_result("add_attraction", {"attraction_name": target_attr}, t_res, t_res.get("active_plan"))
                append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
                append_turn("assistant", msg, lang=lang, agents_used=["TripPlanner"], cards=cards, session_id=session_id, memory_path=memory_path)
                return {
                    "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
                    "agents_used": ["TripPlanner"], "executed_tools": ["add_attraction", "lock_attraction"] if is_lock_cmd else ["add_attraction"],
                    "tasks": [{"agent": "TripPlanner", "step": msg, "status": "done"}],
                    "cards": cards, "active_plan": t_res.get("active_plan"),
                    "preferences": prefs, "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
                }

    # Trip Health Monitor / Remaining Budget summary
    if parsed["is_expense_summary"] or any(w in low_raw for w in ("trip health", "health monitor", "remaining budget", "budget status")):
        h_res = execute_registered_tool("get_trip_health", {}, session_id=session_id, memory_path=memory_path)
        if h_res.get("success"):
            h = h_res["health"]
            cards = _build_cards_from_tool_result("get_trip_health", {}, h_res, active)
            msg = (
                f"Trip Health Status for **{h.get('destination')}**: **{h.get('status')}** ({h.get('status_label')}). "
                f"Actual Spent: **₹{int(round(h.get('actual_expenses', 0))):,}** · "
                f"Estimated Remaining: **₹{int(round(h.get('estimated_remaining_costs', 0))):,}** · "
                f"Projected Total: **₹{int(round(h.get('projected_total_expenditure', 0))):,}** vs ₹{int(round(h.get('total_budget', 0))):,} budget."
            )
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", msg, lang=lang, agents_used=["TripHealthMonitor"], cards=cards, session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
                "agents_used": ["TripHealthMonitor"], "executed_tools": ["get_trip_health"],
                "tasks": [{"agent": "TripHealthMonitor", "step": f"Evaluated Trip Health ({h.get('status')})", "status": "done"}],
                "cards": cards, "active_plan": active or None, "health": h,
                "preferences": prefs, "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }

    # ── 3. Merge Clarified Pending Question if User Answered It ──
    if pending_q:
        p_intent = pending_q.get("pending_intent")
        if p_intent == "plan_travelers":
            draft = dict(pending_q.get("draft") or {})
            if parsed["travelers"] is not None:
                parsed["is_plan"] = True
                parsed["starting_city"] = parsed["starting_city"] or draft.get("starting_city")
                parsed["destination"] = parsed["destination"] or draft.get("destination")
                parsed["days"] = parsed["days"] or draft.get("days")
                parsed["budget"] = parsed["budget"] or draft.get("budget")
                if draft.get("is_tenglish"):
                    parsed["is_tenglish"] = True
                set_session_fields({"pending_question": None}, session_id=session_id, memory_path=memory_path)
            elif not parsed["is_cancel"]:
                q_t = "How many travelers will be going on this trip?"
                append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
                append_turn("assistant", q_t, lang=lang, agents_used=["Concierge"], session_id=session_id, memory_path=memory_path)
                return {
                    "success": True, "language": lang, "reply": q_t, "speech_text": q_t,
                    "agents_used": ["Concierge"], "tasks": [{"agent": "Concierge", "step": "Clarifying traveler count", "status": "done"}],
                    "cards": [], "active_plan": active or None, "preferences": prefs,
                    "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
                }
        elif p_intent == "hotel" and not parsed["is_hotel"]:
            parsed["is_hotel"] = True
        elif p_intent == "ride" and not parsed["is_ride"]:
            parsed["is_ride"] = True
        elif p_intent == "dining" and not parsed["is_dining"]:
            parsed["is_dining"] = True
        elif p_intent == "weather" and not parsed["is_emergency"]:
            parsed["is_emergency"] = True
        set_session_fields({"pending_question": None}, session_id=session_id, memory_path=memory_path)

    # Interactive slot clarification when a fresh Tenglish multi-slot plan has origin+dest+days+budget but omitted travelers
    if (
        parsed["is_plan"]
        and parsed["is_tenglish"]
        and parsed["starting_city"]
        and parsed["destination"]
        and parsed["days"]
        and parsed["budget"]
        and parsed["travelers"] is None
    ):
        draft = {
            "starting_city": parsed["starting_city"],
            "destination": parsed["destination"],
            "days": parsed["days"],
            "budget": parsed["budget"],
            "is_tenglish": True,
        }
        set_session_fields(
            {"pending_question": {"pending_intent": "plan_travelers", "awaiting_slot": "travelers", "draft": draft}},
            session_id=session_id,
            memory_path=memory_path,
        )
        msg_q = (
            f"Sure! Planning **{parsed['starting_city']} → {parsed['destination']}** for **{parsed['days']} days** "
            f"under **₹{parsed['budget']:,}**. Entha mandi travelers velthunnaru (how many travelers are joining)?"
        )
        append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
        append_turn("assistant", msg_q, lang=lang, agents_used=["Concierge"], session_id=session_id, memory_path=memory_path)
        return {
            "success": True, "language": lang, "language_style": "tenglish",
            "reply": msg_q, "speech_text": strip_markdown_for_speech(msg_q),
            "agents_used": ["Concierge"],
            "tasks": [{"agent": "Concierge", "step": "Asked for missing traveler count before building trip", "status": "done"}],
            "cards": [], "executed_tools": ["get_current_trip"],
            "active_plan": active or None, "preferences": prefs,
            "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
        }

    # ── 4. Direct Page Navigation for Non-Technical Users ──
    low_raw = raw_clean.lower()
    active_dest_guess = parsed["destination"] or active.get("destination") or page_ctx.get("destination") or ""
    if "open hotels" in low_raw or "hotels page" in low_raw:
        url = f"/hotels?location={quote_plus(active_dest_guess)}" if active_dest_guess and active_dest_guess.lower() != "all" else "/hotels"
        msg = f"Opening the Hotels page{f' for **{active_dest_guess}**' if active_dest_guess else ''}."
        return {
            "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
            "agents_used": ["NavigationConcierge"], "tasks": [{"agent": "Navigator", "step": "Redirecting to Hotels", "status": "done"}],
            "executed_tools": ["navigate_to_page"],
            "cards": [], "client_action": {"type": "navigate_url", "url": url, "delay_ms": 900},
            "active_plan": active or None, "preferences": prefs,
            "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
        }
    if "open cabs" in low_raw or "cab comparison page" in low_raw or "open rides page" in low_raw:
        url = f"/travel/cabs?location={quote_plus(active_dest_guess)}" if active_dest_guess and active_dest_guess.lower() != "all" else "/travel/cabs"
        msg = f"Opening **Local Cabs & Fare Comparison**{f' for **{active_dest_guess}**' if active_dest_guess else ''}."
        return {
            "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
            "agents_used": ["NavigationConcierge"], "tasks": [{"agent": "Navigator", "step": "Redirecting to Cabs Comparison", "status": "done"}],
            "executed_tools": ["navigate_to_page"],
            "cards": [], "client_action": {"type": "navigate_url", "url": url, "delay_ms": 900},
            "active_plan": active or None, "preferences": prefs,
            "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
        }
    if parsed.get("is_expense_summary") and not parsed["is_plan"]:
        from utils.agents.tool_registry import execute_registered_tool
        exp_res = execute_registered_tool("show_expense_summary", {}, session_id=session_id, memory_path=memory_path)
        if exp_res.get("success"):
            rem = exp_res["remaining_balance"]
            msg = (
                f"**Trip Diary Summary ({exp_res['destination']}):** Total spent **₹{exp_res['grand_total']:,.2f}** "
                f"across {exp_res['expense_count']} entries"
                + (f" (Budget ₹{exp_res['budget']:,.2f} · Remaining **₹{rem:,.2f}**)." if exp_res["budget"] else ".")
            )
            cards_exp = [{"type": "links", "title": "Trip Diary & Expenses", "links": [{"label": "Open Trip Diary", "url": f"/trip-diary?trip_id={exp_res['trip_id']}"}]}]
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", msg, lang=lang, agents_used=["TripDiaryVerifier"], session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
                "agents_used": ["TripDiaryVerifier"], "tasks": [{"agent": "TripDiary", "step": "Fetched Trip Diary expense summary", "status": "done"}],
                "executed_tools": ["show_expense_summary"], "cards": cards_exp,
                "active_plan": active or None, "preferences": prefs,
                "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }
    if "open trip diary" in low_raw or "open diary" in low_raw:
        msg = "Taking you to your **Trip Diary & Expense Tracker**."
        return {
            "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
            "agents_used": ["NavigationConcierge"], "tasks": [{"agent": "Navigator", "step": "Redirecting to Trip Diary", "status": "done"}],
            "cards": [], "client_action": {"type": "navigate_url", "url": "/trip-diary", "delay_ms": 900},
            "active_plan": active or None, "preferences": prefs,
            "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
        }
    if "open dashboard" in low_raw or "open analytics" in low_raw:
        msg = "Opening the **Travel Analytics Dashboard**."
        return {
            "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
            "agents_used": ["NavigationConcierge"], "tasks": [{"agent": "Navigator", "step": "Redirecting to Dashboard", "status": "done"}],
            "cards": [], "client_action": {"type": "navigate_url", "url": "/dashboard", "delay_ms": 900},
            "active_plan": active or None, "preferences": prefs,
            "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
        }

    is_distance_only = bool(parsed.get("is_distance_query") and not parsed["is_plan"] and not parsed["is_ride"])
    if is_distance_only:
        d_orig = parsed.get("pickup") or parsed.get("starting_city") or active.get("starting_city") or page_ctx.get("starting_city") or ""
        d_dest = parsed.get("dropoff") or parsed.get("destination") or active.get("destination") or page_ctx.get("destination") or ""
        d_city = parsed.get("ride_city_hint") or ""
        if d_orig and d_dest:
            rinfo = _resolve_real_road_route(d_city, d_orig, d_dest)
            if rinfo.get("distance_verified") and rinfo.get("distance_km") is not None:
                dk = rinfo["distance_km"]
                dm = rinfo["duration_mins"]
                rsrc = rinfo.get("route_source", "osm_osrm")
                g_note = "Google Maps live traffic" if rsrc == "google_routes" else ("Google Maps verified pins + road route" if str(rsrc).startswith("google_places") else "OpenStreetMap road route")
                msg = f"**{d_orig} → {d_dest}** ({g_note}): **{dk} km** by road (~**{dm} mins** driving)."
                sp = f"From {d_orig} to {d_dest}, the road distance is {dk} kilometers, about {dm} minutes driving."
            else:
                gdet = get_distance_details(d_orig, d_dest)
                dk = gdet.get("distance_km")
                dm = gdet.get("duration_mins")
                ver = gdet.get("verified")
                if ver and dk:
                    dur_txt = f" (~**{dm} mins** by road)" if dm else ""
                    msg = f"**{d_orig} → {d_dest}** ({'Verified distance' if ver else 'Estimate'}): **{dk} km**{dur_txt}."
                    sp = f"The distance from {d_orig} to {d_dest} is approximately {dk} kilometers."
                else:
                    msg = f"Check Google Maps for the exact route from **{d_orig}** to **{d_dest}**."
                    sp = msg
            maps_u = f"https://www.google.com/maps/dir/?api=1&origin={quote_plus(f'{d_orig}, {d_city}' if d_city else d_orig)}&destination={quote_plus(f'{d_dest}, {d_city}' if d_city else d_dest)}&travelmode=driving"
            cards = [{"type": "links", "title": f"Route · {d_orig} → {d_dest}", "links": [{"label": "Open Route on Google Maps", "url": maps_u}]}]
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", msg, lang=lang, agents_used=["GeoRoutingAgent"], session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": msg, "speech_text": sp,
                "agents_used": ["GeoRoutingAgent"], "tasks": [{"agent": "GeoRouting", "step": f"Resolved global route {d_orig} -> {d_dest}", "status": "done"}],
                "cards": cards, "active_plan": active or None, "preferences": prefs,
                "client_action": {"type": "open_url", "url": maps_u, "delay_ms": 0},
                "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }

    # ── 5. Pre-Execution Validation & Slot Collection for Point-to-Point Rides ──
    is_local_ride_only = bool(parsed["is_ride"] and not parsed["is_plan"])
    resolved_dest = parsed["destination"] or active.get("destination") or page_ctx.get("destination")
    has_fresh_route_pair = bool(parsed.get("pickup") and parsed.get("dropoff") and not parsed.get("is_ride_dest_update") and not parsed.get("is_ride_pickup_update"))
    explicit_turn_city = parsed.get("ride_city_hint") or ""
    if is_local_ride_only:
        ride_city_guess = _resolve_ride_city(
            parsed,
            active,
            page_ctx,
            allow_session_fallback=(not has_fresh_route_pair and not explicit_turn_city),
        )
        same_city_as_state = (
            not explicit_turn_city
            and not has_fresh_route_pair
            and (
                not ride_city_guess
                or ride_city_guess.lower() == "all"
                or ride_city_guess.lower() == str(ride_state.get("city") or "").lower()
            )
        )
        if parsed.get("pickup"):
            cur_pk = parsed["pickup"]
        elif same_city_as_state and not parsed.get("is_ride_pickup_update"):
            cur_pk = ride_state.get("pickup_location", "")
        else:
            cur_pk = ""

        if parsed.get("dropoff"):
            cur_dp = parsed["dropoff"]
        elif same_city_as_state and not parsed.get("is_ride_dest_update"):
            cur_dp = ride_state.get("destination", "")
        else:
            cur_dp = ""
        if pending_q and pending_q.get("awaiting_slot") == "pickup_location" and not cur_pk and not parsed["is_cancel"]:
            cur_pk = _normalize_stt_transcript(raw_clean).strip(" .!?").title()
        if pending_q and pending_q.get("awaiting_slot") == "destination" and not cur_dp and not parsed["is_cancel"]:
            cur_dp = _normalize_stt_transcript(raw_clean).strip(" .!?").title()

        # Disambiguate city if user answered city_disambiguation
        if pending_q and pending_q.get("awaiting_slot") == "city_disambiguation":
            cand_city = parsed["destination"] or parsed["starting_city"] or (pending_q.get("candidate_city") if parsed["is_confirm"] else "")
            if cand_city:
                ride_city_guess = cand_city

        # Authoritative passenger_count resolution (never block direct cab-service/provider requests on missing pax)
        explicit_cab_word = any(re.search(rf"\b{w}\b", low_raw) for w in ("cab", "cabs", "taxi", "taxis", "auto", "autos", "bike", "scooter", "rapido", "uber", "ola"))
        wants_direct_cab_services = bool(
            re.search(r"\b(?:cab\s+services?|local\s+services?|local\s+cabs?|all\s+cabs?|compare\s+cabs?|rapido|uber|ola|different\s+tabs?|three\s+tabs?)\b", low_raw)
            or (
                any(re.search(rf"\b{w}\b", low_raw) for w in ("cab", "cabs", "taxi", "taxis"))
                and awaiting_slot != "passenger_count"
                and not cur_pk
                and not cur_dp
            )
        )
        active_dest_low = str(active.get("destination") or "").lower()
        active_matches_turn = bool(active.get("travelers")) and (
            not explicit_turn_city or explicit_turn_city.lower() == active_dest_low
        ) and not (has_fresh_route_pair and not ride_city_guess)
        if parsed["travelers"] is not None:
            auth_pax = parsed["travelers"]
            pax_confirmed = not pax_info.get("needs_confirm", False)
        elif ride_state.get("passenger_count") and same_city_as_state:
            auth_pax = int(ride_state["passenger_count"])
            pax_confirmed = bool(ride_state.get("passenger_confirmed", True))
        elif active_matches_turn:
            auth_pax = int(active["travelers"])
            pax_confirmed = True
        elif (explicit_cab_word and cur_pk and cur_dp) or wants_direct_cab_services:
            auth_pax = 1 if any(w in low_raw for w in ("bike", "scooter")) else (3 if "auto" in low_raw else 4)
            pax_confirmed = True
        else:
            auth_pax = None
            pax_confirmed = False

        # Save incremental structured ride fields without leaking stale city onto new destinations
        rf = parsed.get("ride_fields") or {}
        if explicit_turn_city:
            eff_city = explicit_turn_city
        elif ride_city_guess and ride_city_guess.lower() != "all":
            eff_city = ride_city_guess
        elif same_city_as_state and ride_state.get("city"):
            eff_city = ride_state["city"]
        elif has_fresh_route_pair:
            eff_city = ""
        elif active.get("destination"):
            eff_city = active["destination"]
        else:
            eff_city = "India" if wants_direct_cab_services else "all"
        if eff_city.lower() == "bangalore" and cur_pk.strip().lower() == "planetarium":
            cur_pk = "Jawaharlal Nehru Planetarium"
        pref_provs = rf.get("preferred_providers") or (ride_state.get("preferred_providers") if same_city_as_state else None) or ["Uber", "Ola", "Rapido"]
        if wants_direct_cab_services and any(w in low_raw for w in ("cab service", "cab services", "local service", "local services", "all cabs", "three tabs", "different tabs")):
            pref_provs = ["Uber", "Ola", "Rapido"]

        ride_updates = {
            "city": eff_city if (eff_city and eff_city.lower() != "all") else None,
            "pickup_location": cur_pk or None,
            "destination": cur_dp or None,
            "passenger_count": auth_pax,
            "passenger_confirmed": pax_confirmed if auth_pax is not None else False,
            "travel_date": rf.get("travel_date") or (ride_state.get("travel_date") if same_city_as_state else None),
            "travel_time": rf.get("travel_time") or (ride_state.get("travel_time") if same_city_as_state else None),
            "preferred_vehicle_type": rf.get("preferred_vehicle_type") or (ride_state.get("preferred_vehicle_type") if same_city_as_state else None),
            "budget_preference": rf.get("budget_preference") or (ride_state.get("budget_preference") if same_city_as_state else None) or "lowest_price",
            "preferred_providers": pref_provs,
            "explicit_providers": rf.get("explicit_providers") or [],
        }
        ride_state = update_ride_state(ride_updates, session_id=session_id, memory_path=memory_path)

        # Gate 5A: Ambiguous generic landmark without city context ("from the Planetarium" alone)
        if eff_city.lower() == "all" and "planetarium" in f"{cur_pk} {cur_dp}".lower():
            q_amb = "Did you mean **Jawaharlal Nehru Planetarium in Bengaluru**, or a planetarium in another city?"
            set_session_fields(
                {"pending_question": {"pending_intent": "ride", "awaiting_slot": "city_disambiguation", "candidate_city": "Bangalore"}},
                session_id=session_id,
                memory_path=memory_path,
            )
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", q_amb, lang=lang, agents_used=["Concierge"], session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": q_amb, "speech_text": strip_markdown_for_speech(q_amb),
                "agents_used": ["Concierge"], "tasks": [{"agent": "Concierge", "step": "Requested city clarification for ambiguous landmark", "status": "done"}],
                "cards": [], "active_plan": active or None, "ride_state": ride_state,
                "structured_extraction": ride_state, "preferences": prefs,
                "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }

        # Gate 5B: Confirm uncertain / low-confidence passenger count before searching
        if auth_pax is not None and pax_info.get("needs_confirm"):
            q_conf = f"I understood that **{auth_pax}** {'person' if auth_pax == 1 else 'people'} will be travelling in total. Is that correct?"
            set_session_fields(
                {"pending_confirmation": {"action": "confirm_passenger_count", "passenger_count": auth_pax}},
                session_id=session_id,
                memory_path=memory_path,
            )
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", q_conf, lang=lang, agents_used=["Concierge"], session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": q_conf, "speech_text": strip_markdown_for_speech(q_conf),
                "agents_used": ["Concierge"], "tasks": [{"agent": "Concierge", "step": f"Confirming {auth_pax} total passengers", "status": "done"}],
                "cards": [], "active_plan": active or None, "ride_state": ride_state,
                "structured_extraction": ride_state, "preferences": prefs,
                "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }

        # Gate 5C: Missing or ambiguous passenger_count ("How many people are travelling?")
        if auth_pax is None or pax_info.get("is_ambiguous"):
            route_note = f" from **{cur_pk}** to **{cur_dp}**" if (cur_pk and cur_dp) else (f" to **{cur_dp}**" if cur_dp else "")
            city_note = f" in **{eff_city}**" if eff_city and eff_city.lower() != "all" else ""
            q_pax = pax_info.get("clarify_text") or (
                f"Got it{route_note}{city_note}. How many people will be travelling in total?"
            )
            set_session_fields(
                {"pending_question": {"pending_intent": "ride", "awaiting_slot": "passenger_count"}},
                session_id=session_id,
                memory_path=memory_path,
            )
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", q_pax, lang=lang, agents_used=["Concierge"], session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": q_pax, "speech_text": strip_markdown_for_speech(q_pax),
                "agents_used": ["Concierge"], "tasks": [{"agent": "Concierge", "step": "Validating passenger count before ride search", "status": "done"}],
                "cards": [], "active_plan": active or None, "ride_state": ride_state,
                "structured_extraction": ride_state, "preferences": prefs,
                "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }

        # Gate 5D: Missing destination when not anchored to an active trip or route
        if eff_city.lower() == "all" and not resolved_dest and not cur_dp:
            q_city = "Which city or pickup-to-destination route should I check local rides for?"
            set_session_fields({"pending_question": {"pending_intent": "ride", "awaiting_slot": "destination"}}, session_id=session_id, memory_path=memory_path)
            append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
            append_turn("assistant", q_city, lang=lang, agents_used=["Concierge"], session_id=session_id, memory_path=memory_path)
            return {
                "success": True, "language": lang, "reply": q_city, "speech_text": q_city,
                "agents_used": ["Concierge"], "tasks": [{"agent": "Concierge", "step": "Requested missing destination", "status": "done"}],
                "cards": [], "active_plan": active or None, "ride_state": ride_state,
                "structured_extraction": ride_state, "preferences": prefs,
                "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
            }

    if (parsed["is_hotel"] or parsed["is_ride"] or parsed["is_dining"] or parsed["is_emergency"]) and not resolved_dest and not (is_local_ride_only and ride_state.get("city")) and not parsed["is_plan"]:
        intent_key = "hotel" if parsed["is_hotel"] else ("ride" if parsed["is_ride"] else ("dining" if parsed["is_dining"] else "weather"))
        q_map = {
            "hotel": "Which destination would you like me to find feasible stays in?",
            "ride": "Which city or landmark should I check ride and cab options for?",
            "dining": "Which destination are you dining in?",
            "weather": "Which destination's weather and backup options should I check?",
        }
        q_text = q_map[intent_key]
        set_session_fields({"pending_question": {"pending_intent": intent_key}}, session_id=session_id, memory_path=memory_path)
        append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
        append_turn("assistant", q_text, lang=lang, agents_used=["Concierge"], session_id=session_id, memory_path=memory_path)
        return {
            "success": True, "language": lang, "reply": q_text, "speech_text": q_text,
            "agents_used": ["Concierge"], "tasks": [{"agent": "Concierge", "step": "Requested missing destination", "status": "done"}],
            "cards": [], "active_plan": active or None, "preferences": prefs,
            "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
        }

    # ── 6. Merge Context: New Turn -> Active Plan / Ride State -> Page Context -> Preferences ──
    is_new_trip_request = bool(
        parsed["destination"]
        and active.get("destination")
        and parsed["destination"].lower() != active["destination"].lower()
        and (parsed["is_plan"] or parsed["days"] or parsed["budget"] or parsed["starting_city"])
    )
    starting_city = parsed["starting_city"] or active.get("starting_city") or page_ctx.get("starting_city") or prefs.get("home_city") or "Hyderabad"
    if is_local_ride_only:
        destination = (
            ride_state.get("city")
            or _resolve_ride_city(parsed, active, page_ctx, allow_session_fallback=not has_fresh_route_pair)
            or (parsed.get("dropoff") if has_fresh_route_pair else "")
            or "worldwide"
        )
    else:
        destination = parsed["destination"] or active.get("destination") or page_ctx.get("destination") or "all"

    base_active = {} if is_new_trip_request else active
    if parsed.get("delta_days"):
        base_d = int(base_active.get("days") or page_ctx.get("days") or 3)
        days = max(1, min(30, base_d + int(parsed["delta_days"])))
    else:
        days = parsed["days"] or base_active.get("days") or (3 if is_new_trip_request else int(page_ctx.get("days") or 3))
    alt_days = parsed["alt_days"]
    if is_local_ride_only and ride_state.get("passenger_count"):
        travelers = int(ride_state["passenger_count"])
    else:
        travelers = parsed["travelers"] or base_active.get("travelers") or (2 if is_new_trip_request else int(page_ctx.get("travelers") or 2))

    # Smart default budget when user specifies route + group without stating a number yet
    had_explicit_budget = parsed["budget"] is not None
    default_smart_budget = max(20000, days * travelers * 3000) if (parsed["destination"] and not base_active.get("budget")) else 20000
    budget = parsed["budget"] or base_active.get("budget") or (default_smart_budget if is_new_trip_request else int(page_ctx.get("budget") or default_smart_budget))
    travel_style = parsed["travel_style"] or base_active.get("travel_style") or prefs.get("travel_style") or "all"

    pref_updates = {"preferred_language": lang}
    if parsed["starting_city"] and not is_local_ride_only:
        pref_updates["home_city"] = parsed["starting_city"]
    if parsed["travel_style"]:
        pref_updates["travel_style"] = parsed["travel_style"]
    prefs = update_preferences(pref_updates, session_id=session_id, memory_path=memory_path)

    # ── 7. Standalone Concierge Capabilities (Analytics / Currency / Confirmation / Mutations) ──
    cards = []
    tasks = []
    agents_used = []
    body_sections = []
    speech_parts = []
    client_action = None

    # Confirmation Request before saving trip to Trip Diary
    if parsed["sync_diary"] and not (parsed["is_confirm"] or "confirm" in low_raw):
        target_d = destination if destination.lower() != "all" else (active.get("destination") or "Araku")
        set_session_fields(
            {
                "pending_confirmation": {
                    "action": "save_diary",
                    "params": {
                        "starting_city": starting_city,
                        "destination": target_d,
                        "days": days,
                        "travelers": travelers,
                        "budget": budget,
                    },
                }
            },
            session_id=session_id,
            memory_path=memory_path,
        )
        msg = f"Before I add this to your Trip Diary, please confirm: save **{target_d}** ({days} days, {travelers} travelers, ₹{budget:,} budget)?"
        cards = [
            {
                "type": "confirmation",
                "title": "Confirm Trip Diary Entry",
                "detail": f"{starting_city} → {target_d} • {days} days • {travelers} travelers",
                "confirm_text": "Yes, save to Trip Diary",
                "cancel_text": "Cancel",
            }
        ]
        append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
        append_turn("assistant", msg, lang=lang, agents_used=["Concierge"], session_id=session_id, memory_path=memory_path)
        return {
            "success": True, "language": lang, "reply": msg, "speech_text": strip_markdown_for_speech(msg),
            "agents_used": ["Concierge"], "tasks": [{"agent": "Concierge", "step": "Awaiting confirmation to write Trip Diary", "status": "done"}],
            "cards": cards, "active_plan": active or None, "preferences": prefs,
            "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
        }

    # Analytics / Currency direct queries
    if (parsed["is_analytics"] or parsed["is_currency"]) and not parsed["is_plan"] and not parsed["is_budget_mod"]:
        ac_res = AnalyticsCurrencyAgent().safe_run({
            "analytics_mode": "currency" if parsed["is_currency"] else "analytics",
            "convert_amount": parsed["budget"] or active.get("budget") or 20000,
            "from_currency": "INR",
            "to_currency": parsed["to_currency"],
        })
        agents_used.append(ac_res.agent_name)
        tasks.extend(ac_res.tasks)
        cards.extend(ac_res.cards)
        append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
        append_turn("assistant", ac_res.summary, lang=lang, agents_used=agents_used, tasks=tasks, session_id=session_id, memory_path=memory_path)
        return {
            "success": True, "language": lang, "reply": ac_res.summary, "speech_text": ac_res.speech_summary,
            "agents_used": agents_used, "tasks": tasks, "cards": cards,
            "active_plan": active or None, "preferences": prefs,
            "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
        }

    # ── 8. Dynamic Mutations on Active Trip ──
    mutated_itinerary = None
    mutated_stays = None
    mutated_weather = None

    if parsed["is_remove_dest"] and active.get("destination"):
        active = {}
        destination = "all"
        body_sections.append("Removed the previous destination from your active draft. Let me suggest fresh options that match your budget.")

    if parsed["is_replace_hotel"] and destination.lower() != "all":
        rep = replace_expensive_hotel(active, destination, days, travelers, budget)
        agents_used.append("AccommodationResearchAgent")
        tasks.append({"agent": "Stay Optimizer", "step": f"Matched rated stays for {rep['rooms']} room(s)", "status": "done"})
        body_sections.append(rep["message"])
        speech_parts.append(strip_markdown_for_speech(rep["message"]))
        if rep.get("stays"):
            mutated_stays = rep["stays"]
            cards.append({
                "type": "stays",
                "title": f"Feasible Stays · {destination}",
                "subtitle": f"Sized for {rep['rooms']} room(s) • original property ratings",
                "items": [
                    {
                        "name": s.get("name"),
                        "rating": s.get("rating", "Verified"),
                        "address": s.get("address", destination),
                        "book_url": (s.get("primary_app") or {}).get("url") or f"/hotels?location={quote_plus(destination)}",
                        "external": bool((s.get("primary_app") or {}).get("url")),
                    }
                    for s in rep["stays"]
                ],
                "more_url": f"/hotels?location={quote_plus(destination)}",
            })

    if (parsed.get("named_add_attraction") or parsed.get("named_remove_attraction")) and destination.lower() != "all":
        from utils.agents.tool_registry import execute_registered_tool
        if parsed.get("named_remove_attraction"):
            t_res = execute_registered_tool(
                "remove_attraction",
                {"attraction_name": parsed["named_remove_attraction"]},
                session_id=session_id,
                memory_path=memory_path,
            )
            t_name = "remove_attraction"
        else:
            t_res = execute_registered_tool(
                "add_attraction",
                {"attraction_name": parsed["named_add_attraction"]},
                session_id=session_id,
                memory_path=memory_path,
            )
            t_name = "add_attraction"
        if t_res.get("success") and t_res.get("itinerary"):
            itin_st = t_res["itinerary"]
            mutated_itinerary = itin_st["day_cards"]
            agents_used.append("TravelPlanningAgent")
            tasks.append({"agent": "Itinerary Curator", "step": t_res.get("what_changed") or f"Executed {t_name}", "status": "done"})
            cb = itin_st["cost_breakdown"]
            msg_chg = f"{t_res.get('what_changed')} Updated trip estimate: **₹{cb['total_estimated']:,}** (Remaining: **₹{cb['remaining_budget']:,}**)."
            body_sections.append(msg_chg)
            speech_parts.append(strip_markdown_for_speech(msg_chg))
            active = t_res.get("active_plan") or active
    elif parsed["is_add_activity"] and destination.lower() != "all":
        act_res = add_activities_to_itinerary(active, destination, travel_style or "adventure", days)
        agents_used.append("TravelPlanningAgent")
        tasks.append({"agent": "Itinerary Curator", "step": f"Added {travel_style or 'curated'} highlights", "status": "done"})
        if act_res.get("added_spots"):
            mutated_itinerary = act_res["itinerary_days"]
            msg_act = f"Added **{', '.join(act_res['added_spots'])}** to your {days}-day **{destination}** itinerary."
            body_sections.append(msg_act)
            speech_parts.append(strip_markdown_for_speech(msg_act))

    if parsed["is_weather_reorg"] and destination.lower() != "all":
        w_res = reorganize_itinerary_for_weather(active, destination, days)
        mutated_weather = w_res["weather"]
        mutated_itinerary = w_res["itinerary_days"]
        agents_used.append("EmergencyReplanningAgent")
        tasks.append({"agent": "Weather Replanner", "step": f"Checked {destination} weather & reordered stops", "status": "done"})
        cond = mutated_weather.get("condition", "Clear")
        w_msg = (
            f"Weather in **{destination}** shows **{cond}** ({mutated_weather.get('temp_max', '--')}°C). "
            + ("Prioritized indoor spots (**" + ", ".join(w_res["indoor_spots"][:2]) + "**) for Day 1." if w_res["is_rainy"] and w_res["indoor_spots"] else "Conditions look favorable for outdoor sightseeing.")
        )
        body_sections.append(w_msg)
        speech_parts.append(strip_markdown_for_speech(w_msg))

    # ── 9. Coordinate Specialised Agents for Planning / Stays / Dining / Rides / Weather ──
    agents_to_run = []
    if parsed["is_budget_mod"]:
        if not parsed["destination"] and destination.lower() == "all":
            agents_to_run.append("discovery")
        agents_to_run.extend(["planner", "budget", "accommodation"])
    elif parsed["is_emergency"] and not parsed["is_weather_reorg"]:
        agents_to_run.append("emergency")
    elif parsed["is_hotel"] and not parsed["is_plan"] and not parsed["is_replace_hotel"]:
        agents_to_run.append("accommodation")
    elif parsed["is_discovery"] and not parsed["is_plan"]:
        agents_to_run.extend(["discovery", "budget"])
    elif parsed["is_group"] and not parsed["is_plan"] and not parsed["budget"] and not parsed["is_ride"]:
        agents_to_run.append("group")
    elif parsed["is_plan"] or (not parsed["is_dining"] and not parsed["is_ride"] and not parsed["is_replace_hotel"] and not parsed["is_add_activity"] and not parsed.get("named_remove_attraction") and not parsed["is_weather_reorg"]):
        if destination.lower() == "all":
            agents_to_run.append("discovery")
        agents_to_run.extend(["planner", "budget"])
        if parsed["is_hotel"] or had_explicit_budget or parsed["budget"] or parsed["destination"]:
            agents_to_run.append("accommodation")
        if travelers >= 3 or parsed["is_group"]:
            agents_to_run.append("group")

    ordered_keys = list(dict.fromkeys(agents_to_run))
    is_hotel_only = bool(parsed["is_hotel"] and not parsed["is_plan"])
    per_night_budget = bool(
        is_hotel_only
        and parsed["budget"] is not None
        and (parsed["budget"] <= 10000 or any(w in low_raw for w in ("per night", "a night", "/night", "nightly")))
    )
    shared_ctx = {
        "message": raw_clean,
        "language": lang,
        "starting_city": starting_city,
        "home_city": prefs.get("home_city", ""),
        "destination": destination,
        "days": days,
        "travelers": travelers,
        "budget": budget,
        "travel_style": travel_style,
        "sync_to_diary": False,
        "is_hotel_only": is_hotel_only,
        "per_night_budget": per_night_budget,
    }
    agent_instances = {
        "discovery": DestinationDiscoveryAgent(),
        "planner": TravelPlanningAgent(),
        "budget": BudgetGuardianAgent(),
        "accommodation": AccommodationResearchAgent(),
        "emergency": EmergencyReplanningAgent(),
        "group": GroupCoordinationAgent(),
    }

    planner_data = {}
    budget_data = {}
    accom_data = {}
    group_data = {}
    emerg_data = {}
    selected_stay_snapshot = None
    selected_cost_snapshot = None
    selected_est_snapshot = None
    results = []

    for key in ordered_keys:
        res = agent_instances[key].safe_run(shared_ctx)
        results.append(res)
        if res.agent_name not in agents_used:
            agents_used.append(res.agent_name)
        tasks.extend(res.tasks)
        if key == "discovery" and res.success:
            lead = res.data.get("lead_destination")
            if lead and shared_ctx["destination"].lower() in ("all", "anywhere", ""):
                shared_ctx["destination"] = lead
        elif key == "planner" and res.success:
            planner_data = res.data
            if res.data.get("top_pick"):
                shared_ctx["top_pick"] = res.data["top_pick"]
                shared_ctx["estimated_total"] = res.data["top_pick"].get("Total_Cost", budget)
            if res.data.get("chosen_destination"):
                shared_ctx["destination"] = res.data["chosen_destination"]
        elif key == "budget" and res.success:
            budget_data = res.data
            if res.data.get("estimated_total"):
                shared_ctx["estimated_total"] = res.data["estimated_total"]
        elif key == "accommodation" and res.success:
            accom_data = res.data
            shared_ctx["accom_data"] = res.data
            if parsed.get("is_select_hotel") and res.data.get("recommended_stays"):
                from utils.agents.tool_registry import execute_registered_tool
                sel_res = execute_registered_tool(
                    "compare_hotels",
                    {"destination": shared_ctx["destination"], "mode": "best_value", "guests": travelers, "select_top": True},
                    session_id=session_id,
                    memory_path=memory_path,
                )
                if sel_res.get("success") and sel_res.get("selected_hotel"):
                    sh = sel_res["selected_hotel"]
                    mem_after = load_memory(session_id=session_id, memory_path=memory_path)
                    ap_now = mem_after.get("active_plan") or {}
                    selected_stay_snapshot = sh
                    selected_cost_snapshot = ap_now.get("cost_breakdown")
                    selected_est_snapshot = ap_now.get("estimated_total")
                    rem_after = (selected_cost_snapshot or {}).get("remaining_budget")
                    rem_note = f" Updated remaining budget: **₹{int(rem_after):,}**." if rem_after is not None else ""
                    sel_msg = f"Selected **{sh.get('name')}** ({sh.get('recommendation_reason') or 'Best Value stay'}).{rem_note}"
                    body_sections.append(sel_msg)
                    speech_parts.append(strip_markdown_for_speech(sel_msg))
        elif key == "group" and res.success:
            group_data = res.data
        elif key == "emergency" and res.success:
            emerg_data = res.data

    final_dest = canonical_place_name(shared_ctx["destination"])
    if final_dest.lower() == "all":
        final_dest = "" if is_local_ride_only else "Araku"

    # Build dining & ride bundles whenever requested!
    if parsed["is_dining"]:
        d_text, d_speech, d_card = _build_dining_bundle(final_dest or "India", travelers, lang=lang)
        agents_used.append("DiningConcierge")
        tasks.append({"agent": "Dining Concierge", "step": f"Curated dining for {final_dest or 'destination'}", "status": "done"})
        body_sections.append(d_text)
        speech_parts.append(d_speech)
        cards.append(d_card)

    if parsed["is_ride"]:
        ride_pk = ride_state.get("pickup_location") or parsed.get("pickup", "")
        ride_dp = ride_state.get("destination") or parsed.get("dropoff", "")
        r_text, r_speech, r_card = _build_ride_bundle(
            final_dest,
            travelers,
            pickup=ride_pk,
            dropoff=ride_dp,
            lang=lang,
            raw_text=raw_clean,
            preferred_providers=ride_state.get("preferred_providers"),
            preferred_vehicle_type=ride_state.get("preferred_vehicle_type"),
            budget_preference=ride_state.get("budget_preference", "lowest_price"),
            explicit_providers=ride_state.get("explicit_providers"),
        )
        agents_used.append("RideConcierge")
        active_prov_label = ", ".join(t["provider"] for t in (r_card.get("launch_tabs") or [])[:3]) or "Local Cabs"
        tasks.append({"agent": "Ride Concierge", "step": f"Compared {active_prov_label} ({final_dest or f'{ride_pk} -> {ride_dp}'}) for {travelers} pax", "status": "done"})
        body_sections.append(r_text)
        speech_parts.append(r_speech)
        cards.append(r_card)

        wants_ride_launch = any(
            re.search(rf"\b{re.escape(w)}\b", low_raw)
            for w in ("search", "book", "open", "launch", "service", "services", "cabs", "cab", "rapido", "uber", "ola", "compare", "tabs", "show")
        )
        if wants_ride_launch:
            ride_urls = r_card.get("compare_urls") or [it["book_url"] for it in r_card.get("items", []) if it.get("book_url")]
            lowest = r_card.get("lowest_pick") or {}
            client_action = {
                "type": "open_ride",
                "label": f"Opening {', '.join(t['provider'] for t in (r_card.get('launch_tabs') or [])[:3]) or 'Rapido, Uber, Ola'} in separate tabs",
                "best_url": lowest.get("book_url") or (ride_urls[0] if ride_urls else r_card.get("maps_url")),
                "urls": ride_urls[:3],
                "maps_url": r_card.get("maps_url"),
                "pickup": ride_pk,
                "dropoff": ride_dp,
                "delay_ms": 0,
            }

    # Optional comparison when user asked "three or four days"
    alt_day_summary = ""
    if alt_days and alt_days != days:
        alt_guide = get_destination_master_guide(final_dest, "", days=alt_days)
        alt_itin = alt_guide.get("enthusiastic_itinerary", [])
        extra_day = alt_itin[-1] if len(alt_itin) >= alt_days else None
        extra_spots = ", ".join(s.get("title") for s in (extra_day or {}).get("slots", [])[:2] if s.get("title"))
        alt_day_summary = f"\n\n**{alt_days}-Day Option:** Adding Day {alt_days} lets you comfortably cover {extra_spots or 'additional sightseeing and relaxed dining'}."

    # Persist updated active plan
    est_total = selected_est_snapshot or budget_data.get("estimated_total") or shared_ctx.get("estimated_total") or budget
    stays_list = mutated_stays or accom_data.get("recommended_stays") or []
    itin_days = mutated_itinerary or [
        {
            "day_number": d.get("day_number"),
            "highlights": [sl.get("title") for sl in d.get("slots", [])[:3] if sl.get("title")],
        }
        for d in (planner_data.get("itinerary") or [])[:days]
    ] or active.get("itinerary_days", [])

    if is_local_ride_only and active.get("destination"):
        saved_active = active
    else:
        latest_active = (load_memory(session_id=session_id, memory_path=memory_path).get("active_plan") or {})
        preserved_hotel = selected_stay_snapshot or (None if is_new_trip_request else (latest_active.get("selected_hotel") or active.get("selected_hotel")))
        preserved_attractions = None if is_new_trip_request else (latest_active.get("selected_attractions") or active.get("selected_attractions"))
        preserved_breakdown = selected_cost_snapshot or (None if is_new_trip_request else (latest_active.get("cost_breakdown") or active.get("cost_breakdown")))
        plan_snapshot = {
            "starting_city": starting_city,
            "destination": final_dest,
            "days": days,
            "travelers": travelers,
            "budget": budget,
            "estimated_total": est_total,
            "within_budget": not bool(budget_data.get("is_over_budget", est_total > budget)),
            "travel_style": travel_style,
            "recommended_stays": [
                {"name": s.get("name"), "price": s.get("price"), "rating": s.get("rating")}
                for s in stays_list[:3]
            ],
            "selected_hotel": preserved_hotel,
            "selected_attractions": preserved_attractions,
            "cost_breakdown": preserved_breakdown,
            "itinerary_days": itin_days,
            "last_weather": mutated_weather or emerg_data.get("weather") or active.get("last_weather"),
            "diary_trip_id": group_data.get("diary_trip_id") or active.get("diary_trip_id"),
        }
        saved_active = save_active_plan(
            plan_snapshot,
            archive_existing=is_new_trip_request,
            session_id=session_id,
            memory_path=memory_path,
        )

    # Assemble structured concierge Cards (Itinerary, Stays, Weather, Quick Navigation)
    if itin_days and (planner_data or mutated_itinerary):
        cards.append({
            "type": "itinerary",
            "title": f"{days}-Day Itinerary · {starting_city} → {final_dest}",
            "subtitle": f"{travelers} travelers • Est. ₹{int(est_total):,}",
            "days": itin_days[:4],
            "apply_params": {
                "starting_city": starting_city,
                "target_state": final_dest,
                "days": days,
                "travelers": travelers,
                "budget": max(int(budget), int(est_total)) if not had_explicit_budget else int(budget),
                "budget_currency": "INR",
            } if page_ctx.get("on_results") else None,
        })

    if stays_list and not mutated_stays:
        rooms = math.ceil(travelers / 2.0)
        ncap = accom_data.get("nightly_cap") or budget
        g_hotels_url = accom_data.get("google_hotels_url") or (
            f"https://www.google.com/travel/hotels?q={quote_plus(f'best hotels in {final_dest} under {ncap} rupees')}"
        )
        cards.append({
            "type": "stays",
            "title": f"Recommended Stays · {final_dest}",
            "subtitle": f"{rooms} room(s) needed • original property ratings",
            "items": [
                {
                    "name": s.get("name"),
                    "rating": s.get("rating", "Verified"),
                    "address": s.get("address", final_dest),
                    "book_url": (s.get("primary_app") or {}).get("url") or f"/hotels?location={quote_plus(final_dest)}",
                    "external": bool((s.get("primary_app") or {}).get("url")),
                }
                for s in stays_list[:3]
            ],
            "google_hotels_url": g_hotels_url,
            "more_url": f"/hotels?location={quote_plus(final_dest)}",
        })

        if is_hotel_only and (had_explicit_budget or "google" in low_raw) and not client_action:
            client_action = {
                "type": "open_url",
                "label": f"Opening Google Hotels for {final_dest} (under ₹{int(ncap):,}/night)",
                "url": g_hotels_url,
                "delay_ms": 900,
            }
    elif is_hotel_only and accom_data.get("google_hotels_url"):
        g_hotels_url = accom_data["google_hotels_url"]
        cards.append({
            "type": "stays",
            "title": f"Google Hotels · {final_dest}",
            "subtitle": f"Live prices under ₹{int(accom_data.get('nightly_cap') or budget):,}/night",
            "items": [],
            "google_hotels_url": g_hotels_url,
            "more_url": f"/hotels?location={quote_plus(final_dest)}",
        })
        if (had_explicit_budget or "google" in low_raw) and not client_action:
            client_action = {
                "type": "open_url",
                "label": f"Opening Google Hotels for {final_dest}",
                "url": g_hotels_url,
                "delay_ms": 900,
            }

    if emerg_data:
        w = emerg_data.get("weather", {})
        cards.append({
            "type": "weather",
            "title": f"Weather & Support · {final_dest}",
            "condition": w.get("condition", "Clear"),
            "temp": f"{w.get('temp_max', '--')}°C / {w.get('temp_min', '--')}°C",
            "backups": emerg_data.get("indoor_backups", [])[:3],
        })

    # Hands-Free Auto-Navigation (`client_action`) when planning from Home / Planner / Hotels, OR when starting a new destination/route while already on results.html!
    wants_page_apply = any(w in low_raw for w in ("update page", "update the page", "apply to page", "refresh page", "locate me"))
    should_nav_planner = (
        (parsed["is_plan"] and parsed["destination"] and not page_ctx.get("on_results") and not parsed["is_ride"])
        or (parsed["is_plan"] and (is_new_trip_request or (parsed["starting_city"] and parsed["destination"])) and not parsed["is_ride"])
        or (wants_page_apply and final_dest.lower() != "all")
    )
    if should_nav_planner:
        # Preserve State target (e.g. "Goa", "Kerala") when user explicitly asked for a State so results.html lists all spots in that State
        nav_target = parsed["destination"] if (parsed["destination"] and any(parsed["destination"].lower() == s.lower() for s in STATE_INFO.keys())) else final_dest
        nav_budget = max(int(budget), int(est_total)) if not had_explicit_budget else int(budget)
        client_action = {
            "type": "navigate_planner",
            "label": f"Opening your {days}-day {nav_target} trip",
            "params": {
                "starting_city": starting_city,
                "target_state": nav_target,
                "days": days,
                "travelers": travelers,
                "budget": nav_budget,
                "budget_currency": "INR",
            },
            "delay_ms": 1500,
        }

    # Synthesize crisp concierge prose in logical order: Plan/Budget -> Itinerary Highlights -> Stays -> Dining/Rides -> Navigation
    header_prefix = _localize_header_note(lang, final_dest, days, budget)
    concise_parts = []
    if results:
        if planner_data or budget_data:
            over_flag = bool(budget_data.get("is_over_budget"))
            rem_inr = int(budget_data.get("remaining_inr", budget - est_total))
            if lang == "te-IN":
                margin_txt = f"బడ్జెట్ కంటే ₹{abs(rem_inr):,} ఎక్కువ" if over_flag else f"బడ్జెట్‌లో ₹{rem_inr:,} ఆదా అవుతాయి"
                concise_parts.append(
                    f"**{starting_city} → {final_dest}** కోసం **{days} రోజులు**, **{travelers} మంది** ట్రిప్ సిద్ధం చేశాను "
                    f"(అంచనా మొత్తం **₹{int(est_total):,}** / బడ్జెట్ **₹{budget:,}** — {margin_txt})."
                )
                if over_flag and budget_data.get("under_budget_alternatives"):
                    alt0 = budget_data["under_budget_alternatives"][0]
                    concise_parts.append(f"బడ్జెట్‌లో సరిపోయే ప్రత్యామ్నాయం: **{alt0['Destination']}** (**₹{alt0['Total_Cost']:,}**).")
            elif lang == "hi-IN":
                margin_txt = f"बजट से ₹{abs(rem_inr):,} अधिक" if over_flag else f"बजट में ₹{rem_inr:,} बचते हैं"
                concise_parts.append(
                    f"**{starting_city} → {final_dest}** के लिए **{days} दिन**, **{travelers} यात्रियों** की योजना तैयार है "
                    f"(अनुमानित कुल **₹{int(est_total):,}** / बजट **₹{budget:,}** — {margin_txt})."
                )
                if over_flag and budget_data.get("under_budget_alternatives"):
                    alt0 = budget_data["under_budget_alternatives"][0]
                    concise_parts.append(f"बजट में बेहतर विकल्प: **{alt0['Destination']}** (**₹{alt0['Total_Cost']:,}**).")
            else:
                concise_parts.append(
                    f"I have prepared your **{days}-day {starting_city} → {final_dest}** plan for **{travelers} traveler{'s' if travelers > 1 else ''}** "
                    f"(estimated total **₹{int(est_total):,}** vs **₹{budget:,}** budget"
                    + (f" — ₹{abs(rem_inr):,} over target" if over_flag else f" — ₹{rem_inr:,} under budget")
                    + ")."
                )
                if over_flag and budget_data.get("under_budget_alternatives"):
                    alt0 = budget_data["under_budget_alternatives"][0]
                    concise_parts.append(f"Under-budget alternative: **{alt0['Destination']}** at **₹{alt0['Total_Cost']:,}**.")
        else:
            for r in results:
                if r.summary:
                    concise_parts.append(r.summary)

    if stays_list and not mutated_stays:
        stay_bits = [
            f"**{s.get('name')}** (★ {s.get('rating', 'Verified')})"
            for s in stays_list[:2]
        ]
        if lang == "te-IN":
            concise_parts.append("సరిపోయే హోటల్స్: " + " · ".join(stay_bits) + ".")
        elif lang == "hi-IN":
            concise_parts.append("उपयुक्त होटल विकल्प: " + " · ".join(stay_bits) + ".")
        else:
            stay_label = "Feasible stay pick: " if len(stays_list[:2]) == 1 else "Feasible stay picks: "
            concise_parts.append(stay_label + " · ".join(stay_bits) + ".")

    concise_parts.extend(body_sections)

    if client_action and client_action["type"] == "navigate_planner":
        if lang == "te-IN":
            concise_parts.append("పూర్తి ట్రిప్ వివరాల పేజీని ఇప్పుడే తెరుస్తున్నాను.")
        elif lang == "hi-IN":
            concise_parts.append("अब मैं आपको पूरी ट्रिप के रिजल्ट पेज पर ले जा रहा हूँ।")
        else:
            concise_parts.append("Taking you to the full trip results page now—stay, dining & itinerary references are ready below.")

    reply_md = header_prefix + "\n\n".join(concise_parts) + alt_day_summary

    # Build clean voice spoken summary matching selected/transmitted language
    if client_action and client_action["type"] == "navigate_planner":
        if lang == "te-IN":
            speech = f"{starting_city} నుండి {final_dest}కు {travelers} మందికి {days} రోజుల ట్రిప్ సిద్ధం చేశాను. పూర్తి వివరాల పేజీని తెరుస్తున్నాను."
        elif lang == "hi-IN":
            speech = f"{starting_city} से {final_dest} के लिए {travelers} यात्रियों की {days} दिन की योजना तैयार है। अब रिजल्ट पेज खोल रहा हूँ।"
        else:
            speech = (
                f"I have planned your {days}-day trip from {starting_city} to {final_dest} for {travelers} travelers. "
                f"Opening the full trip results page now—once there, you can ask me about stays, dining, extending days, or booking a cab."
            )
    elif speech_parts:
        speech = " ".join(speech_parts)
    elif budget_data:
        alts = budget_data.get("under_budget_alternatives") or []
        speech = _localize_voice_intro(
            lang, final_dest, days, budget,
            bool(budget_data.get("is_over_budget")),
            int(budget_data.get("remaining_inr", 0)),
            under_alt=alts[0]["Destination"] if alts else None,
        )
        if stays_list:
            top_stay = stays_list[0]
            top_rating = top_stay.get('rating', 'verified')
            if lang == "te-IN":
                speech += f" ఉత్తమ హోటల్ {top_stay.get('name')}, రేటింగ్ {top_rating} స్టార్లు."
            elif lang == "hi-IN":
                speech += f" सबसे अच्छा होटल {top_stay.get('name')} है, रेटिंग {top_rating} स्टार।"
            else:
                speech += f" Top stay pick is {top_stay.get('name')}, rated {top_rating} stars."
        if alt_day_summary and lang == "en-IN":
            speech += f" I also included a {alt_days}-day comparison on screen."
    elif results and results[0].speech_summary:
        speech = " ".join(r.speech_summary for r in results[:2] if r.speech_summary)
    else:
        speech = strip_markdown_for_speech(reply_md)

    append_turn("user", raw_clean, lang=lang, session_id=session_id, memory_path=memory_path)
    append_turn(
        "assistant",
        reply_md,
        lang=lang,
        agents_used=agents_used,
        tasks=tasks,
        cards=cards,
        session_id=session_id,
        memory_path=memory_path,
    )

    executed_tools = []
    if planner_data:
        executed_tools.append("create_trip_plan")
    if parsed["is_budget_mod"]:
        executed_tools.append("update_trip_budget")
    if parsed.get("delta_days") or parsed.get("is_extend"):
        executed_tools.append("change_trip_duration")
    if parsed["is_hotel"] or parsed.get("is_select_hotel"):
        executed_tools.append("compare_hotels")
    if parsed["is_ride"]:
        executed_tools.append("compare_cabs")
    if parsed.get("named_add_attraction"):
        executed_tools.append("add_attraction")
    if parsed.get("named_remove_attraction"):
        executed_tools.append("remove_attraction")
    if client_action and client_action.get("type") in ("navigate_url", "navigate_planner"):
        executed_tools.append("navigate_to_page")
    if not executed_tools:
        executed_tools.append("get_current_trip")

    return {
        "success": True,
        "language": lang,
        "language_style": "tenglish" if parsed.get("is_tenglish") else lang,
        "reply": reply_md,
        "speech_text": strip_markdown_for_speech(speech, max_chars=520),
        "agents_used": agents_used,
        "executed_tools": executed_tools,
        "tasks": tasks,
        "cards": cards,
        "client_action": client_action,
        "active_plan": saved_active,
        "ride_state": ride_state or None,
        "structured_extraction": ride_state if is_local_ride_only else {
            "city": final_dest,
            "starting_city": starting_city,
            "destination": final_dest,
            "passenger_count": travelers,
            "days": days,
            "budget": budget,
        },
        "preferences": prefs,
        "saved_plans": list_saved_plans(session_id=session_id, memory_path=memory_path),
    }
