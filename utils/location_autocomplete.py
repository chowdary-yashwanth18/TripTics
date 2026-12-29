# ============================================================
# utils/location_autocomplete.py  -  Intelligent Geo Autocomplete
# ============================================================
"""
Real-dataset geographic autocomplete engine for TripTics:
- Sources: data/destinations.csv, STATE_INFO, STATE_DISTRICTS, VERIFIED_ATTRACTIONS_REGISTRY.
- Supports partial matching, case-insensitive lookup, common Indian spelling aliases
  (e.g. Vizag -> Visakhapatnam, Aruku -> Araku, Bangalore -> Bengaluru),
  duplicate elimination, and consistent canonical location identifiers.
- Never invents/fabricates locations not grounded in TripTics datasets.
"""

import difflib
import re
from utils.data_loader import load_destinations
from utils.places_api import VERIFIED_ATTRACTIONS_REGISTRY
from utils.state_districts import STATE_DISTRICTS
from utils.state_info import STATE_INFO


_SPELLING_ALIASES = {
    "vizag": "visakhapatnam",
    "vizak": "visakhapatnam",
    "waltair": "visakhapatnam",
    "vishakhapatnam": "visakhapatnam",
    "vishakapatnam": "visakhapatnam",
    "visakapatnam": "visakhapatnam",
    "aruku": "araku",
    "araku valley": "araku",
    "rajamandri": "rajahmundry",
    "rajamahendri": "rajahmundry",
    "rajahmundri": "rajahmundry",
    "rajamundry": "rajahmundry",
    "rajamahendravaram": "rajahmundry",
    "bangalore": "bengaluru",
    "banglore": "bengaluru",
    "blr": "bengaluru",
    "trivandrum": "thiruvananthapuram",
    "cochin": "kochi",
    "kochin": "kochi",
    "pondicherry": "puducherry",
    "pondy": "puducherry",
    "mysore": "mysuru",
    "ooty": "ooty",
    "udhagamandalam": "ooty",
    "banaras": "varanasi",
    "benaras": "varanasi",
    "kashi": "varanasi",
    "calcutta": "kolkata",
    "bombay": "mumbai",
    "madras": "chennai",
    "baroda": "vadodara",
    "allahabad": "prayagraj",
    "simla": "shimla",
    "cuddapah": "kadapa",
    "hyd": "hyderabad",
    "hyderbad": "hyderabad",
    "del": "delhi",
    "new delhi": "delhi",
    "bom": "mumbai",
    "maa": "chennai",
    "vtz": "visakhapatnam",
    "tirupathi": "tirupati",
    "thirupati": "tirupati",
    "vijaywada": "vijayawada",
    "bezawada": "vijayawada",
    "bza": "vijayawada",
    "aruku": "araku",
    "aruku valley": "araku",
    "lammasingi": "lambasingi",
    "lambasinghi": "lambasingi",
    "sreesailam": "srisailam",
    "gandicota": "gandikota",
    "lepakshi": "lepakshi",
    "simhachalam": "visakhapatnam",
    "విశాఖపట్నం": "visakhapatnam",
    "వైజాగ్": "visakhapatnam",
    "అరకు": "araku",
    "తిరుపతి": "tirupati",
    "విజయవాడ": "vijayawada",
    "శ్రీశైలం": "srisailam",
}

_INDEX_CACHE = None


def _slug(val):
    return re.sub(r"[^a-z0-9]+", "_", str(val or "").strip().lower()).strip("_")


def _build_location_index():
    global _INDEX_CACHE
    if _INDEX_CACHE is not None:
        return _INDEX_CACHE

    entries = []
    seen_ids = set()

    def _add(name, kind, state="", subtitle="", aliases=None):
        clean_name = re.sub(r"\s+", " ", str(name or "").strip())
        if not clean_name or len(clean_name) < 2:
            return
        cid = f"{kind}:{_slug(clean_name)}"
        if cid in seen_ids:
            return
        seen_ids.add(cid)
        all_aliases = [a.lower() for a in (aliases or []) if a]
        entries.append({
            "id": _slug(clean_name),
            "canonical_id": cid,
            "name": clean_name,
            "state": str(state or "").strip(),
            "kind": kind,
            "subtitle": subtitle or (f"{kind} · {state}" if state else kind),
            "_search_blob": " ".join([clean_name.lower(), str(state or "").lower(), *all_aliases]),
        })

    # 1) Destinations & attractions from CSV dataset
    try:
        df = load_destinations()
        for _, row in df.iterrows():
            dest = str(row.get("Destination") or "").strip()
            st = str(row.get("State") or "").strip()
            dtype = str(row.get("Type") or "Destination").strip().title()
            if dest and dest.lower() != "nan":
                rev_aliases = [k for k, v in _SPELLING_ALIASES.items() if v == dest.lower()]
                _add(dest, "Tourist Destination", state=st, subtitle=f"{dtype} Destination · {st}", aliases=rev_aliases)
            if st and st.lower() != "nan":
                _add(st, "State / Region", state=st, subtitle="State / Region")
            raw_attrs = str(row.get("Attractions") or "")
            for a in raw_attrs.split(","):
                an = a.strip()
                if an and len(an) >= 3 and an.lower() != "nan":
                    _add(an, "Attraction", state=dest or st, subtitle=f"Attraction in {dest or st}")
    except Exception:
        pass

    # 2) Verified States & Districts
    for st in STATE_INFO.keys():
        _add(st, "State / Region", state=st, subtitle="State / Union Territory")
    for st, dlist in (STATE_DISTRICTS or {}).items():
        for d in (dlist or []):
            rev_aliases = [k for k, v in _SPELLING_ALIASES.items() if v == str(d).strip().lower()]
            _add(d, "City / District", state=st, subtitle=f"City / District · {st}", aliases=rev_aliases)

    # 3) Verified Attractions Registry
    for city_key, items in (VERIFIED_ATTRACTIONS_REGISTRY or {}).items():
        for item in (items or []):
            aname = item.get("name")
            if aname:
                _add(aname, "Attraction", state=city_key.title(), subtitle=f"Verified Attraction · {city_key.title()}")

    _INDEX_CACHE = entries
    return entries


def search_locations(query, kind="all", limit=10):
    """
    Case-insensitive, alias-aware partial search across known geographic entries.
    Never fabricates unknown locations.
    """
    raw_q = re.sub(r"\s+", " ", str(query or "").strip())
    if not raw_q:
        return []
    q_low = raw_q.lower()
    expanded_q = _SPELLING_ALIASES.get(q_low, q_low)
    if expanded_q == q_low:
        for alias_k, alias_v in _SPELLING_ALIASES.items():
            if alias_k.startswith(q_low) and len(q_low) >= 3:
                expanded_q = alias_v
                break

    idx = _build_location_index()
    kind_low = str(kind or "all").strip().lower()

    scored = []
    seen_names = set()
    for item in idx:
        if kind_low == "city" and item["kind"] == "Attraction":
            continue
        nm_low = item["name"].lower()
        blob = item["_search_blob"]

        score = 0
        if nm_low == q_low or nm_low == expanded_q:
            score = 100
        elif nm_low.startswith(q_low) or nm_low.startswith(expanded_q):
            score = 85
        elif any(w.startswith(q_low) or w.startswith(expanded_q) for w in nm_low.split()):
            score = 72
        elif q_low in nm_low or expanded_q in nm_low:
            score = 55
        elif q_low in blob or expanded_q in blob:
            score = 40
        else:
            continue

        # Prefer Destinations/Cities ahead of granular Attractions unless explicitly matching attraction
        if item["kind"] in ("Tourist Destination", "City / District"):
            score += 8
        elif item["kind"] == "State / Region":
            score += 4

        dedup_key = nm_low
        if dedup_key in seen_names:
            continue
        seen_names.add(dedup_key)
        scored.append((score, len(item["name"]), item))

    scored.sort(key=lambda t: (-t[0], t[1], t[2]["name"]))
    lim = max(1, min(25, int(limit or 10)))
    return [
        {
            "id": it["id"],
            "canonical_id": it["canonical_id"],
            "name": it["name"],
            "state": it["state"],
            "kind": it["kind"],
            "subtitle": it["subtitle"],
        }
        for _, _, it in scored[:lim]
    ]


def resolve_canonical_place(place_name):
    """
    Resolves STT phonetic variations and common aliases (e.g. 'Rajamandri' -> 'Rajahmundry',
    'Vishakhapatnam' -> 'Visakhapatnam') against verified TripTics destinations & states.
    """
    raw = re.sub(r"\s+", " ", str(place_name or "").strip())
    if not raw:
        return ""
    low = raw.lower()
    if low in ("all", "anywhere", "anywhere in the world", "worldwide"):
        return raw

    if low in _SPELLING_ALIASES:
        target = _SPELLING_ALIASES[low]
        idx = _build_location_index()
        exact_target = next((it["name"] for it in idx if it["name"].lower() == target and it["kind"] != "Attraction"), None)
        return exact_target or target.title()

    idx = _build_location_index()
    city_items = [it for it in idx if it["kind"] in ("Tourist Destination", "State / Region", "City / District")]
    exact = next((it["name"] for it in city_items if it["name"].lower() == low), None)
    if exact:
        return exact

    if len(low) >= 5:
        by_low = {it["name"].lower(): it["name"] for it in city_items}
        matches = difflib.get_close_matches(low, list(by_low.keys()), n=1, cutoff=0.75)
        if matches:
            return by_low[matches[0]]

    return raw
