# utils/rides.py
"""
Country-Specific Ride-Hailing, Taxi & Local Transit Engine.
Dynamically provides localized ride services (e.g. Grab, Gojek, Be & Mai Linh for Vietnam;
GO Taxi & S.RIDE for Japan; Careem for UAE; Lyft & Uber for North America; Rapido, Ola & Uber for India)
with realistic fares computed from actual pickup and drop-off tourist locations and distance.
"""

import hashlib
import json
import math
import random
import re
import time
import urllib.parse
import urllib.request
from utils.currency import get_currency_info

_OSM_GEOCODE_CACHE = {}
_OSRM_ROUTE_CACHE = {}
_GOOGLE_PLACE_CACHE = {}
_GOOGLE_ROUTES_DISABLED_UNTIL = 0.0
_GOOGLE_PLACES_DISABLED_UNTIL = 0.0
_PHOTON_DISABLED_UNTIL = 0.0
_NOMINATIM_DISABLED_UNTIL = 0.0
_OSRM_DISABLED_UNTIL = 0.0
_MISS_CACHE_TTL_SEC = 600


def _haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _get_google_key():
    try:
        from utils.places_api import get_google_api_key
        return get_google_api_key()
    except Exception:
        return None


_BROAD_REGION_TOKENS = {
    "all", "local area", "india", "usa", "united states", "america", "canada",
    "uk", "united kingdom", "england", "scotland", "france", "germany", "italy",
    "spain", "switzerland", "europe", "australia", "new zealand", "japan",
    "thailand", "vietnam", "indonesia", "malaysia", "south korea", "uae",
    "brazil", "mexico", "south africa", "kenya", "egypt", "andhra pradesh",
    "telangana", "karnataka", "kerala", "tamil nadu", "maharashtra", "rajasthan",
    "gujarat", "himachal pradesh", "uttarakhand", "jammu", "kashmir", "punjab",
    "west bengal", "odisha", "assam", "california", "texas", "florida", "new york",
}

_LANDMARK_TO_CITY_CACHE = None

_SEED_LANDMARK_TO_CITY = {
    "rk beach": "Visakhapatnam",
    "ramakrishna beach": "Visakhapatnam",
    "rushikonda": "Visakhapatnam",
    "rushikonda beach": "Visakhapatnam",
    "kailasagiri": "Visakhapatnam",
    "yarada beach": "Visakhapatnam",
    "yarada": "Visakhapatnam",
    "simhachalam": "Visakhapatnam",
    "bheemili": "Visakhapatnam",
    "ins kursura": "Visakhapatnam",
    "submarine museum": "Visakhapatnam",
    "dolphin's nose": "Visakhapatnam",
    "gajuwaka": "Visakhapatnam",
    "maddilapalem": "Visakhapatnam",
    "mvp colony": "Visakhapatnam",
    "siripuram": "Visakhapatnam",
    "jagadamba": "Visakhapatnam",
    "cmr central": "Visakhapatnam",
    "cmr shopping mall": "Visakhapatnam",
    "vizag": "Visakhapatnam",
    "charminar": "Hyderabad",
    "golconda": "Hyderabad",
    "gachibowli": "Hyderabad",
    "hitech city": "Hyderabad",
    "hitec city": "Hyderabad",
    "secunderabad": "Hyderabad",
    "ramoji film city": "Hyderabad",
    "borra caves": "Araku",
    "katiki waterfalls": "Araku",
    "padmapuram": "Araku",
    "baga beach": "Goa",
    "calangute beach": "Goa",
    "anjuna beach": "Goa",
    "panaji": "Goa",
    "koramangala": "Bengaluru",
    "indiranagar": "Bengaluru",
    "majestic": "Bengaluru",
    "lalbagh": "Bengaluru",
    "marina beach": "Chennai",
    "t nagar": "Chennai",
    "juhu beach": "Mumbai",
    "bandra": "Mumbai",
    "andheri": "Mumbai",
    "connaught place": "Delhi",
    "india gate": "Delhi",
    "basar": "Basara",
    "gnana saraswati temple": "Basara",
    "sri gnana saraswati temple": "Basara",
}

_DISAMBIGUATED_OSM_COORDS = {
    "ramakrishna beach, visakhapatnam": (17.7113339, 83.3182993),
    "rushikonda beach, visakhapatnam": (17.7817203, 83.3851591),
    # Verified coordinates disambiguating same-name towns/dams in other districts/countries
    "banaganapalle, yaganti": (15.31706, 78.23154),
    "yaganti": (15.35069, 78.1385),
    "yaganti temple, yaganti": (15.35069, 78.1385),
    "eturunagaram, bogatha": (18.33915, 80.42808),
    "bogatha": (18.47653, 80.49991),
    "bogatha waterfall, bogatha": (18.47653, 80.49991),
    "basara": (18.88167, 77.95278),
    "basar, basara": (18.88338, 77.95771),
    "gnana saraswati temple, basara": (18.87771, 77.95619),
    "sri gnana saraswati temple, basara": (18.87771, 77.95619),
    "bandipur": (11.66403, 76.62852),
    "gundlupet, bandipur": (11.8094, 76.6883),
    "bandipur national park, bandipur": (11.66403, 76.62852),
    "kabini": (11.97801, 76.3525),
    "hd kote, kabini": (12.08809, 76.32957),
    "kabini dam, kabini": (11.97801, 76.3525),
    "halebidu": (13.2157, 75.9914),
    "hassan, halebidu": (13.00351, 76.10034),
    "hoysaleswara temple, halebidu": (13.21259, 75.99415),
    "ponmudi": (8.76028, 77.11667),
    "ponmudi, ponmudi": (8.76028, 77.11667),
    "ponmudi hill station, ponmudi": (8.76028, 77.11667),
    "vithura, ponmudi": (8.66065, 77.13846),
    "alibaug": (18.6474, 72.8742),
    "mandwa jetty, alibaug": (18.8049, 72.88212),
    "alibaug beach, alibaug": (18.63903, 72.8718),
    "ha long bay": (20.95045, 107.07336),
    "tuan chau, ha long bay": (20.93515, 106.9856),
    "ha long, ha long bay": (20.95045, 107.07336),
    "hoi an": (15.87972, 108.33194),
    "hoi an ancient town, hoi an": (15.87972, 108.33194),
    "da nang international airport, hoi an": (16.0544, 108.2022),
    "phu quoc": (10.23333, 103.95),
    "phu quoc international airport, phu quoc": (10.17167, 103.99111),
    "duong dong, phu quoc": (10.22583, 103.96083),
    "tokyo station, tokyo": (35.68118, 139.76721),
    "shibuya, tokyo": (35.65944, 139.70056),
    "cancun": (21.1619, -86.8515),
    "cancun international airport, cancun": (21.03653, -86.87708),
    "cancun hotel zone, cancun": (21.11695, -86.75696),
}


def _build_landmark_city_map():
    global _LANDMARK_TO_CITY_CACHE
    if _LANDMARK_TO_CITY_CACHE is not None:
        return _LANDMARK_TO_CITY_CACHE
    mapping = dict(_SEED_LANDMARK_TO_CITY)
    try:
        csv_idx = _load_csv_dest_index()
        for dkey, meta in (csv_idx or {}).items():
            dname = str(meta.get("destination") or "").strip()
            if dkey and dname:
                mapping.setdefault(dkey, dname)
                for attr in (meta.get("attractions") or []):
                    alow = str(attr or "").strip().lower()
                    if len(alow) >= 6:
                        mapping.setdefault(alow, dname)
    except Exception:
        pass
    try:
        from utils.geography import CITY_COORDINATES
        for ckey in (CITY_COORDINATES or {}):
            ck = str(ckey or "").strip().lower()
            if ck and ck not in _BROAD_REGION_TOKENS and len(ck) >= 3:
                mapping.setdefault(ck, ck.title())
    except Exception:
        pass
    try:
        from utils.places_api import VERIFIED_ATTRACTIONS_REGISTRY
        for city_key, places in (VERIFIED_ATTRACTIONS_REGISTRY or {}).items():
            clean_city = str(city_key or "").strip().title()
            if not clean_city or clean_city.lower() in _BROAD_REGION_TOKENS:
                continue
            mapping[clean_city.lower()] = clean_city
            for item in (places or []):
                pname = str(item.get("name") or "").strip().lower()
                if len(pname) >= 5 and pname not in mapping:
                    mapping[pname] = clean_city
    except Exception:
        pass
    _LANDMARK_TO_CITY_CACHE = mapping
    return mapping


_POI_SUFFIX_STRIP_RE = re.compile(
    r"\b(wildlife sanctuary|national park safari|national park|amusement park|water park|hill station|ancient town|river boat|boat & jeep|safari|barrage|railway station|junction|bus stand|bus station|international airport|airport)\b",
    re.IGNORECASE,
)


def _relax_place_query(text):
    """Strips generic trailing facility nouns as a fallback when full POI names miss OSM."""
    s = _POI_SUFFIX_STRIP_RE.sub("", str(text or ""))
    s = re.sub(r"\s+", " ", s).strip(" ,.-")
    return s


def _city_anchor_from_table(city):
    c_low = str(city or "").strip().lower()
    if not c_low or c_low in _BROAD_REGION_TOKENS:
        return None
    if c_low in _DISAMBIGUATED_OSM_COORDS:
        return _DISAMBIGUATED_OSM_COORDS[c_low]
    try:
        from utils.geography import CITY_COORDINATES
        if c_low in CITY_COORDINATES:
            return CITY_COORDINATES[c_low]
    except Exception:
        pass
    return None


def normalize_ride_place_query(text):
    """Expands abbreviated local landmark names so OSM/Google resolve the intended landmark cleanly."""
    s = re.sub(r"\s+", " ", str(text or "").strip())
    if not s:
        return s
    s = re.sub(r"\brk\s+beach\b", "Ramakrishna Beach", s, flags=re.IGNORECASE)
    s = re.sub(r"\bvizag\b|\bvishakhapatnam\b", "Visakhapatnam", s, flags=re.IGNORECASE)
    if re.fullmatch(r"rushikonda", s, flags=re.IGNORECASE):
        s = "Rushikonda Beach"
    return s


_CSV_DEST_INDEX_CACHE = None


def _load_csv_dest_index():
    """Loads all 193 curated destinations from data/destinations.csv with State, Type & Attractions."""
    global _CSV_DEST_INDEX_CACHE
    if _CSV_DEST_INDEX_CACHE is not None:
        return _CSV_DEST_INDEX_CACHE
    idx = {}
    try:
        import os
        import csv
        csv_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "destinations.csv")
        if os.path.exists(csv_path):
            with open(csv_path, "r", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    dname = str(row.get("Destination") or "").strip()
                    if not dname:
                        continue
                    attrs = []
                    for raw_a in str(row.get("Attractions") or "").split(","):
                        cleaned = re.sub(r"\s*\([^)]*\)", "", raw_a).strip(" -.")
                        if cleaned:
                            attrs.append(cleaned)
                    idx[dname.lower()] = {
                        "destination": dname,
                        "state": str(row.get("State") or "").strip(),
                        "type": str(row.get("Type") or "").strip(),
                        "attractions": attrs,
                    }
    except Exception:
        pass
    _CSV_DEST_INDEX_CACHE = idx
    return idx


def get_realistic_default_route(location):
    """
    Returns an authentic (pickup, dropoff) pair for ANY of TripTics's 193+ destinations
    using real stations, gateway towns, and CSV tourist spots instead of fabricating
    nonexistent `<Place> Railway Station`, `<NaturePark> Bus Stand`, or `City Center`.
    """
    loc = normalize_ride_place_query(str(location or "").strip())
    low = loc.lower()
    exact_hubs = {
        "visakhapatnam": ("Visakhapatnam Railway Station", "RK Beach"),
        "goa": ("Madgaon Junction Railway Station", "Panaji"),
        "panaji": ("Panaji KTC Bus Stand", "Baga Beach"),
        "calangute": ("Panaji KTC Bus Stand", "Calangute Beach"),
        "baga": ("Panaji KTC Bus Stand", "Baga Beach"),
        "palolem": ("Madgaon Junction Railway Station", "Palolem Beach"),
        "dudhsagar": ("Kulem Railway Station", "Dudhsagar Waterfalls"),
        "hyderabad": ("Secunderabad Railway Station", "Charminar"),
        "bengaluru": ("KSR Bengaluru City Junction", "MG Road"),
        "bangalore": ("KSR Bengaluru City Junction", "MG Road"),
        "araku": ("Araku Railway Station", "Borra Caves"),
        "araku valley": ("Araku Railway Station", "Borra Caves"),
        "lambasingi": ("Chintapalli", "Lambasingi"),
        "maredumilli": ("Rampachodavaram", "Maredumilli"),
        "horsley hills": ("Madanapalle", "Horsley Hills"),
        "papikondalu": ("Rajahmundry", "Pattiseema"),
        "gandikota": ("Jammalamadugu", "Gandikota Fort"),
        "belum caves": ("Tadipatri", "Belum Caves"),
        "coringa": ("Kakinada Town", "Coringa Wildlife Sanctuary"),
        "talakona": ("Tirupati", "Talakona Waterfalls"),
        "suryalanka": ("Bapatla Railway Station", "Suryalanka Beach"),
        "pulicat lake": ("Sullurpeta", "Pulicat Lake"),
        "nallamala": ("Srisailam", "Nallamala Forest"),
        "kuntala": ("Nirmal", "Kuntala Waterfall"),
        "bogatha": ("Eturunagaram", "Bogatha Waterfall"),
        "laknavaram": ("Mulugu", "Laknavaram Lake"),
        "tirupati": ("Tirupati Railway Station", "Alipiri Gate"),
        "mumbai": ("Chhatrapati Shivaji Maharaj Terminus", "Gateway of India"),
        "delhi": ("New Delhi Railway Station", "India Gate"),
        "new delhi": ("New Delhi Railway Station", "India Gate"),
        "chennai": ("Chennai Central", "Marina Beach"),
        "jaipur": ("Jaipur Junction", "Hawa Mahal"),
        "kolkata": ("Howrah Station", "Victoria Memorial"),
        "kochi": ("Ernakulam Junction", "Fort Kochi"),
        "rajahmundry": ("Rajahmundry Railway Station", "Dowleswaram Barrage"),
        "vijayawada": ("Vijayawada Junction", "Kanaka Durga Temple"),
        "kakinada": ("Kakinada Town", "Coringa Wildlife Sanctuary"),
        "srikakulam": ("Srikakulam Road", "Arasavalli"),
        "munnar": ("Aluva Railway Station", "Munnar"),
        "coorg": ("Madikeri", "Abbey Falls"),
        "ooty": ("Ooty Railway Station", "Government Botanical Garden"),
        "kodaikanal": ("Kodaikanal Road", "Kodaikanal Lake"),
        "manali": ("Manali Mall Road", "Hadimba Devi Temple"),
        "shimla": ("Shimla Railway Station", "The Ridge"),
        "wayanad": ("Kalpetta", "Edakkal Caves"),
        "gokarna": ("Gokarna Road Railway Station", "Om Beach"),
        "pondicherry": ("Puducherry Railway Station", "Promenade Beach"),
        "puducherry": ("Puducherry Railway Station", "Promenade Beach"),
        "udaipur": ("Udaipur City Railway Station", "City Palace"),
        "varanasi": ("Varanasi Junction", "Dashashwamedh Ghat"),
        "agra": ("Agra Cantt Railway Station", "Taj Mahal"),
        "amritsar": ("Amritsar Junction", "Golden Temple"),
        "srinagar": ("Srinagar Airport", "Dal Lake"),
        "gulmarg": ("Srinagar", "Gulmarg"),
        "leh": ("Leh Airport", "Pangong Lake"),
        "kutch": ("Bhuj Railway Station", "Dhordo"),
        "gir national park": ("Junagadh", "Sasan Gir"),
        "darjeeling": ("New Jalpaiguri", "Darjeeling"),
        "gangtok": ("Siliguri", "Gangtok"),
        "shillong": ("Guwahati", "Shillong"),
        "cherrapunji": ("Shillong", "Nohkalikai Falls"),
        "kaziranga": ("Guwahati", "Kaziranga"),
        "sundarbans": ("Canning", "Sundarbans"),
        "grand canyon": ("Flagstaff", "Grand Canyon South Rim"),
        "serengeti": ("Arusha", "Serengeti National Park"),
        "ha long bay": ("Tuan Chau", "Ha Long"),
        "hoi an": ("Da Nang International Airport", "Hoi An Ancient Town"),
        "phu quoc": ("Phu Quoc International Airport", "Duong Dong"),
        "yaganti": ("Banaganapalle", "Yaganti Temple"),
        "basara": ("Basar", "Gnana Saraswati Temple"),
        "bandipur": ("Gundlupet", "Bandipur National Park"),
        "kabini": ("HD Kote", "Kabini Dam"),
        "halebidu": ("Hassan", "Hoysaleswara Temple"),
        "ponmudi": ("Vithura", "Ponmudi"),
        "alibaug": ("Mandwa Jetty", "Alibaug Beach"),
        "cancun": ("Cancun International Airport", "Cancun Hotel Zone"),
        "swiss alps": ("Interlaken", "Jungfraujoch"),
        "london": ("Heathrow Airport", "Big Ben"),
        "tokyo": ("Tokyo Station", "Shibuya"),
        "dubai": ("Dubai International Airport", "Burj Khalifa"),
        "singapore": ("Changi Airport", "Marina Bay Sands"),
        "bangkok": ("Suvarnabhumi Airport", "Grand Palace"),
        "hanoi": ("Noi Bai International Airport", "Hoan Kiem Lake"),
        "da nang": ("Da Nang International Airport", "My Khe Beach"),
        "ubud": ("Ngurah Rai International Airport", "Ubud"),
        "chiang mai": ("Chiang Mai International Airport", "Wat Phra That Doi Suthep"),
    }
    if low in exact_hubs:
        return exact_hubs[low]

    csv_idx = _load_csv_dest_index()
    meta = csv_idx.get(low) or {}
    clean_city = meta.get("destination") or loc or "Visakhapatnam"
    dtype = str(meta.get("type") or "").strip()
    attrs = meta.get("attractions") or []

    first_spot = attrs[0] if attrs else None
    if not first_spot:
        try:
            from utils.places_api import VERIFIED_ATTRACTIONS_REGISTRY
            spots = VERIFIED_ATTRACTIONS_REGISTRY.get(low) or []
            if spots:
                first_spot = str(spots[0].get("name") or "").strip()
        except Exception:
            pass

    station_name = None
    try:
        from utils.train_service import STATION_CODES
        if low in STATION_CODES:
            station_name = STATION_CODES[low]["name"]
    except Exception:
        pass

    nature_kw = ("hills", "falls", "lake", "caves", "park", "sanctuary", "bay", "alps", "canyon", "sagar", "beach", "island")
    if station_name:
        pickup_hub = station_name
    elif dtype in ("Hill", "Nature", "Beach", "Temple") or any(w in low for w in nature_kw):
        pickup_hub = clean_city
    else:
        pickup_hub = f"{clean_city} Bus Stand"

    dropoff_hub = first_spot or clean_city
    if pickup_hub.lower() == dropoff_hub.lower() and len(attrs) > 1:
        dropoff_hub = attrs[1]
    elif pickup_hub.lower() == dropoff_hub.lower() and meta.get("state"):
        dropoff_hub = clean_city if pickup_hub != clean_city else meta["state"]
    return (pickup_hub, dropoff_hub)


def infer_city_for_route(pickup, dropoff, provided_city=""):
    """
    Infers the true city from known landmarks/hubs when provided_city is blank, broad,
    stale (e.g. from an earlier plan), or accidentally set to the drop-off landmark name.
    """
    raw_city = normalize_ride_place_query(provided_city)
    lmap = _build_landmark_city_map()
    p_low = str(pickup or "").strip().lower()
    d_low = str(dropoff or "").strip().lower()
    p_norm = normalize_ride_place_query(pickup).lower()
    d_norm = normalize_ride_place_query(dropoff).lower()

    # Only check one normalized query per endpoint so one field cannot double-vote
    endpoint_txts = []
    for pair in ((p_norm, p_low), (d_norm, d_low)):
        chosen = pair[0] or pair[1]
        if chosen and chosen not in endpoint_txts:
            endpoint_txts.append(chosen)

    inferred_hits = []
    for txt in endpoint_txts:
        if txt in lmap:
            inferred_hits.append(lmap[txt])
            continue
        for key, cname in sorted(lmap.items(), key=lambda kv: -len(kv[0])):
            if len(key) >= 6 and (key in txt) and re.search(rf"\b{re.escape(key)}\b", txt):
                inferred_hits.append(cname)
                break

    if inferred_hits:
        # Unanimous 2-endpoint city consensus or missing/broad/self city overrides stale ride_state city
        top_inferred = max(set(inferred_hits), key=inferred_hits.count)
        c_low = raw_city.lower()
        if (
            not c_low
            or c_low in _BROAD_REGION_TOKENS
            or c_low in ("all", "local area")
            or c_low == d_low
            or c_low == p_low
            or (raw_city.lower() != top_inferred.lower() and len(set(inferred_hits)) == 1 and len(inferred_hits) >= 2)
        ):
            return top_inferred
    c_low = raw_city.lower()
    if c_low in ("all", "local area", ""):
        return ""
    if raw_city.lower() in lmap:
        return lmap[raw_city.lower()]
    return raw_city


def _geocode_google_place(query_text, bias_pt=None, max_dist_km=140.0):
    """Resolves exact Google Maps Place coordinates, formatted address & Place ID via Places API (New)."""
    global _GOOGLE_PLACES_DISABLED_UNTIL
    q = str(query_text or "").strip()
    if not q or time.time() < _GOOGLE_PLACES_DISABLED_UNTIL:
        return None
    key = _get_google_key()
    if not key:
        return None
    bkey = f"gp|{q.lower()}|{round(bias_pt[0], 1)},{round(bias_pt[1], 1)}" if bias_pt else f"gp|{q.lower()}"
    cached = _GOOGLE_PLACE_CACHE.get(bkey)
    if cached is not None:
        exp_ts, val = cached
        if val is not None or time.time() < exp_ts:
            return val

    payload = {"textQuery": q, "maxResultCount": 3}
    if bias_pt:
        payload["locationBias"] = {
            "circle": {
                "center": {"latitude": float(bias_pt[0]), "longitude": float(bias_pt[1])},
                "radius": 50000.0,
            }
        }
    try:
        req = urllib.request.Request(
            "https://places.googleapis.com/v1/places:searchText",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Goog-Api-Key": key,
                "X-Goog-FieldMask": "places.id,places.displayName,places.formattedAddress,places.location",
            },
            method="POST",
        )
        data = json.loads(urllib.request.urlopen(req, timeout=3.0).read().decode("utf-8"))
        for place in (data.get("places") or []):
            loc = place.get("location") or {}
            if "latitude" not in loc or "longitude" not in loc:
                continue
            lat, lon = float(loc["latitude"]), float(loc["longitude"])
            if bias_pt and _haversine_km(bias_pt[0], bias_pt[1], lat, lon) > max_dist_km:
                continue
            disp = ((place.get("displayName") or {}).get("text") or "").strip() or q
            pid = (place.get("id") or "").strip()
            faddr = (place.get("formattedAddress") or "").strip()
            val = {"lat": lat, "lon": lon, "name": disp, "place_id": pid, "formatted_address": faddr}
            _GOOGLE_PLACE_CACHE[bkey] = (0, val)
            return val
    except urllib.error.HTTPError as he:
        if he.code in (401, 403, 429):
            _GOOGLE_PLACES_DISABLED_UNTIL = time.time() + 1800.0
            return None
    except Exception:
        pass

    _GOOGLE_PLACE_CACHE[bkey] = (time.time() + _MISS_CACHE_TTL_SEC, None)
    return None


def _resolve_google_route(pt1, pt2, origin_q, dest_q):
    """Queries Google Routes API v2 (TRAFFIC_AWARE) first when authorized on the API key."""
    global _GOOGLE_ROUTES_DISABLED_UNTIL
    if time.time() < _GOOGLE_ROUTES_DISABLED_UNTIL:
        return None
    key = _get_google_key()
    if not key:
        return None

    def _wp(pt_meta, fallback_addr):
        if pt_meta and pt_meta.get("place_id"):
            return {"placeId": pt_meta["place_id"]}
        if pt_meta:
            return {"location": {"latLng": {"latitude": pt_meta["lat"], "longitude": pt_meta["lon"]}}}
        return {"address": fallback_addr}

    payload = {
        "origin": _wp(pt1, origin_q),
        "destination": _wp(pt2, dest_q),
        "travelMode": "DRIVE",
        "routingPreference": "TRAFFIC_AWARE",
        "languageCode": "en-US",
        "units": "METRIC",
    }
    try:
        req = urllib.request.Request(
            "https://routes.googleapis.com/directions/v2:computeRoutes",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Goog-Api-Key": key,
                "X-Goog-FieldMask": "routes.distanceMeters,routes.duration",
            },
            method="POST",
        )
        data = json.loads(urllib.request.urlopen(req, timeout=3.5).read().decode("utf-8"))
        routes = data.get("routes") or []
        if routes:
            rt = routes[0]
            meters = float(rt.get("distanceMeters") or 0)
            dur_str = str(rt.get("duration") or "0s").rstrip("s")
            secs = float(dur_str or 0)
            if meters > 0:
                dist_km = max(0.5, round(meters / 1000.0, 1))
                dur_mins = max(4, int(round(secs / 60.0))) if secs > 0 else max(6, int(round(dist_km * 2.6 + 3)))
                return (dist_km, dur_mins, True, "google_routes")
    except urllib.error.HTTPError as he:
        if he.code in (401, 403):
            _GOOGLE_ROUTES_DISABLED_UNTIL = time.time() + 600.0
    except Exception:
        pass
    return None


def _estimate_urban_traffic_mins(city, dist_km, free_mins):
    """Calibrates realistic daytime city-traffic travel time from free-flow duration & distance."""
    c_low = str(city or "").lower()
    metro_heavy = any(k in c_low for k in (
        "bangalore", "bengaluru", "mumbai", "delhi", "new delhi", "hyderabad",
        "chennai", "kolkata", "pune", "gurugram", "gurgaon", "noida", "ahmedabad"
    ))
    if dist_km <= 18.0:
        if metro_heavy:
            # Indian metro daytime speed averages ~19-21 km/h with signals/junctions
            pace_mins = (dist_km / 20.0) * 60.0 + 3.0
            scaled_free = free_mins * 1.9 + 4.0
        else:
            # Tier-2 urban traffic averages ~25-27 km/h
            pace_mins = (dist_km / 26.0) * 60.0 + 3.0
            scaled_free = free_mins * 1.55 + 4.0
        return max(6, int(round(max(pace_mins, scaled_free))))
    if dist_km <= 45.0:
        # Outer ring road / regional town corridor (18-45 km)
        return max(15, int(round(max(free_mins * 1.25 + 4.0, (dist_km / 38.0) * 60.0 + 4.0))))
    # Inter-town / highway drive (> 45 km)
    return max(30, int(round(free_mins * 1.15 + 5.0)))


def _geocode_osm_candidates(query_text, bias_pt=None, max_dist_km=120.0, expected_city="", limit=6):
    """Returns scored OSM candidates [(lat, lon, meta_city, score)] using Photon + Nominatim globally."""
    norm_q = normalize_ride_place_query(query_text)
    key = str(norm_q or "").strip().lower()
    if not key:
        return []
    if key in _DISAMBIGUATED_OSM_COORDS:
        cand = _DISAMBIGUATED_OSM_COORDS[key]
        if not bias_pt or _haversine_km(bias_pt[0], bias_pt[1], cand[0], cand[1]) <= max_dist_km:
            return [(cand[0], cand[1], expected_city or "", 100)]

    bkey = f"cands|{key}|{expected_city.lower()}|{round(bias_pt[0], 1)},{round(bias_pt[1], 1)}" if bias_pt else f"cands|{key}|{expected_city.lower()}"
    cached = _OSM_GEOCODE_CACHE.get(bkey)
    if cached is not None:
        exp_ts, val = cached
        if val or time.time() < exp_ts:
            return val or []

    global _PHOTON_DISABLED_UNTIL, _NOMINATIM_DISABLED_UNTIL
    exp_low = str(expected_city or "").strip().lower()
    q_tokens = [t for t in re.findall(r"[a-z0-9]{3,}", key) if t not in ("the", "and", "road", "near", "city", "center")]
    candidates = []

    # 1) Primary: OpenStreetMap Nominatim (when not throttled by 429/629)
    if time.time() >= _NOMINATIM_DISABLED_UNTIL:
        try:
            url = f"https://nominatim.openstreetmap.org/search?format=jsonv2&limit={limit}&q=" + urllib.parse.quote_plus(norm_q)
            if bias_pt:
                vb = f"{bias_pt[1]-0.9:.4f},{bias_pt[0]+0.9:.4f},{bias_pt[1]+0.9:.4f},{bias_pt[0]-0.9:.4f}"
                url += f"&viewbox={vb}&bounded=0"
            req = urllib.request.Request(url, headers={"User-Agent": "TripTicsTravelApp/2.1 (verified-routing)"})
            res = json.loads(urllib.request.urlopen(req, timeout=2.8).read().decode("utf-8"))
            for idx, item in enumerate(res or []):
                lat, lon = float(item["lat"]), float(item["lon"])
                if bias_pt and _haversine_km(bias_pt[0], bias_pt[1], lat, lon) > max_dist_km:
                    continue
                disp = str(item.get("display_name") or "").lower()
                cat = str(item.get("category") or "").lower()
                score = 14 + max(0, limit - idx)
                if exp_low and exp_low in disp:
                    score += 10
                if cat in ("tourism", "natural", "railway", "amenity", "leisure", "place", "aeroway"):
                    score += 4
                token_hits = sum(1 for t in q_tokens if t in disp)
                score += token_hits * 2
                candidates.append((lat, lon, disp, score))
        except urllib.error.HTTPError as he:
            if he.code in (403, 429, 629) or he.code >= 400:
                _NOMINATIM_DISABLED_UNTIL = time.time() + 300.0
        except Exception:
            pass

    # 2) High-speed reliable global backup: ArcGIS World GeocodeServer (with location bias)
    strong_nom_match = bool(candidates and (not exp_low or any(exp_low in c[2] for c in candidates)))
    if not strong_nom_match:
        try:
            aurl = (
                "https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates"
                "?f=json&maxLocations=" + str(limit) + "&SingleLine=" + urllib.parse.quote_plus(norm_q)
            )
            if bias_pt:
                aurl += f"&location={bias_pt[1]:.5f},{bias_pt[0]:.5f}"
            areq = urllib.request.Request(aurl, headers={"User-Agent": "TripTicsTravelApp/2.1"})
            adata = json.loads(urllib.request.urlopen(areq, timeout=2.8).read().decode("utf-8"))
            for idx, cand in enumerate(adata.get("candidates") or []):
                loc = cand.get("location") or {}
                if "y" not in loc or "x" not in loc:
                    continue
                lat, lon = float(loc["y"]), float(loc["x"])
                if bias_pt and _haversine_km(bias_pt[0], bias_pt[1], lat, lon) > max_dist_km:
                    continue
                addr = str(cand.get("address") or "").lower()
                sc_val = float(cand.get("score") or 0)
                if sc_val < 65:
                    continue
                token_hits = sum(1 for t in q_tokens if t in addr)
                min_hits = 2 if (len(q_tokens) >= 3 and not exp_low) else 1
                if q_tokens and token_hits < min_hits:
                    continue
                score = 10 + max(0, limit - idx) + token_hits * 3
                if exp_low and exp_low in addr:
                    score += 8
                candidates.append((lat, lon, addr, score))
        except Exception:
            pass

    # 3) Secondary OSM Photon fallback (token-verified)
    strong_any = bool(candidates and (not exp_low or any(exp_low in c[2] for c in candidates)))
    if not strong_any and time.time() >= _PHOTON_DISABLED_UNTIL:
        try:
            purl = f"https://photon.komoot.io/api/?limit={limit}&q=" + urllib.parse.quote_plus(norm_q)
            if bias_pt:
                purl += f"&lat={bias_pt[0]:.5f}&lon={bias_pt[1]:.5f}"
            preq = urllib.request.Request(purl, headers={"User-Agent": "TripTicsTravelApp/2.1 (verified-routing)"})
            pdata = json.loads(urllib.request.urlopen(preq, timeout=2.5).read().decode("utf-8"))
            for idx, feat in enumerate(pdata.get("features") or []):
                coords = (feat.get("geometry") or {}).get("coordinates") or []
                if len(coords) < 2:
                    continue
                lat, lon = float(coords[1]), float(coords[0])
                if bias_pt and _haversine_km(bias_pt[0], bias_pt[1], lat, lon) > max_dist_km:
                    continue
                props = feat.get("properties") or {}
                city_hit = " ".join(str(props.get(k) or "") for k in ("name", "city", "county", "state", "district")).lower()
                osm_key = str(props.get("osm_key") or "").lower()
                token_hits = sum(1 for t in q_tokens if t in city_hit)
                if q_tokens and token_hits == 0:
                    continue
                score = max(0, limit - idx) + token_hits * 3
                if exp_low and exp_low in city_hit:
                    score += 8
                if osm_key in ("tourism", "natural", "railway", "amenity", "leisure", "place", "aeroway"):
                    score += 3
                candidates.append((lat, lon, city_hit, score))
        except urllib.error.HTTPError as he:
            if he.code in (403, 429, 629):
                _PHOTON_DISABLED_UNTIL = time.time() + 120.0
        except Exception:
            pass

    # 4) Wikipedia GeoSearch backup for landmarks, waterfalls, caves & sanctuaries worldwide
    if not candidates:
        try:
            wurl = (
                "https://en.wikipedia.org/w/api.php?action=query&generator=search"
                "&gsrsearch=" + urllib.parse.quote_plus(norm_q) + "&gsrlimit=3&prop=coordinates&format=json"
            )
            wreq = urllib.request.Request(wurl, headers={"User-Agent": "TripTicsTravelApp/2.1 (contact@triptics.app)"})
            wdata = json.loads(urllib.request.urlopen(wreq, timeout=2.5).read().decode("utf-8"))
            pages = (wdata.get("query") or {}).get("pages") or {}
            for p in pages.values():
                coords = (p.get("coordinates") or [None])[0]
                if not coords:
                    continue
                lat, lon = float(coords["lat"]), float(coords["lon"])
                if bias_pt and _haversine_km(bias_pt[0], bias_pt[1], lat, lon) > max_dist_km:
                    continue
                title = str(p.get("title") or "").lower()
                candidates.append((lat, lon, f"{title} {exp_low}", 8))
        except Exception:
            pass

    candidates.sort(key=lambda x: -x[3])
    _OSM_GEOCODE_CACHE[bkey] = (0 if candidates else time.time() + _MISS_CACHE_TTL_SEC, candidates)
    return candidates


def _geocode_osm_point(query_text, bias_pt=None, max_dist_km=120.0, expected_city=""):
    cands = _geocode_osm_candidates(query_text, bias_pt=bias_pt, max_dist_km=max_dist_km, expected_city=expected_city)
    if cands:
        return (cands[0][0], cands[0][1])
    return None


def _resolve_real_road_route(location, clean_pickup, clean_dropoff):
    """
    Resolves road distance & travel time checking Google first:
      1) Google Routes API v2 (TRAFFIC_AWARE) when enabled/authorized
      2) Google Places API (New) exact pickup/dropoff coordinates + OSRM driving road path + urban traffic model
      3) Bounded OpenStreetMap (Nominatim/Photon) + OSRM + coherent multi-candidate pair matching worldwide
    Returns dict: {distance_km, duration_mins, distance_verified, route_source, pickup_meta, dropoff_meta}
    """
    p_low = clean_pickup.lower()
    d_low = clean_dropoff.lower()
    if not clean_pickup or not clean_dropoff or p_low.startswith("current location") or d_low.startswith("top tourist spot"):
        return {"distance_km": None, "duration_mins": None, "distance_verified": False, "route_source": "unverified"}
    if p_low == d_low:
        return {"distance_km": 0.5, "duration_mins": 5, "distance_verified": True, "route_source": "exact_same"}

    city = infer_city_for_route(clean_pickup, clean_dropoff, location)
    c_low = city.lower()
    is_broad = c_low in _BROAD_REGION_TOKENS
    if c_low in ("all", "local area", ""):
        city = ""
        c_low = ""

    norm_pk = normalize_ride_place_query(clean_pickup)
    norm_dp = normalize_ride_place_query(clean_dropoff)
    cache_key = f"{c_low}|{norm_pk.lower()}|{norm_dp.lower()}"
    rcached = _OSRM_ROUTE_CACHE.get(cache_key)
    if rcached is not None:
        exp_ts, val = rcached
        if val.get("distance_verified") or time.time() < exp_ts:
            return val

    # Resolve city anchor center quickly from CITY_COORDINATES first, then Google/OSM
    city_meta = None
    city_pt = None if (not city or is_broad) else _city_anchor_from_table(city)
    if city and not is_broad and city_pt is None:
        city_meta = _geocode_google_place(city)
        city_pt = (city_meta["lat"], city_meta["lon"]) if city_meta else _geocode_osm_point(city, expected_city=city)

    q1 = f"{norm_pk}, {city}" if (city and city.lower() not in norm_pk.lower()) else norm_pk
    q2 = f"{norm_dp}, {city}" if (city and city.lower() not in norm_dp.lower()) else norm_dp

    # Resolve Pickup & Dropoff via Google Places API (New) first when quota/key allows
    gp1 = _geocode_google_place(q1, bias_pt=city_pt) or (
        _geocode_google_place(f"{city} {norm_pk}", bias_pt=city_pt) if city else None
    ) or (
        _geocode_google_place(norm_pk, bias_pt=city_pt) if city else None
    )
    gp2 = _geocode_google_place(q2, bias_pt=city_pt) or (
        _geocode_google_place(f"{city} {norm_dp}", bias_pt=city_pt) if city else None
    ) or (
        _geocode_google_place(norm_dp, bias_pt=city_pt) if city else None
    )

    pt1 = (gp1["lat"], gp1["lon"]) if gp1 else None
    pt2 = (gp2["lat"], gp2["lon"]) if gp2 else None

    # Attempt 1: Live Google Routes API v2 (TRAFFIC_AWARE)
    g_rt = _resolve_google_route(gp1, gp2, q1, q2)
    if g_rt:
        val = {
            "distance_km": g_rt[0],
            "duration_mins": g_rt[1],
            "distance_verified": True,
            "route_source": g_rt[3],
            "pickup_meta": gp1,
            "dropoff_meta": gp2,
            "city_meta": city_meta,
        }
        _OSRM_ROUTE_CACHE[cache_key] = (0, val)
        return val

    used_google_pins = bool(gp1 and gp2)
    rel_pk = _relax_place_query(norm_pk)
    rel_dp = _relax_place_query(norm_dp)

    def _resolve_point_with_relax(primary_q, raw_norm, relaxed_norm):
        pt = _geocode_osm_point(primary_q, bias_pt=city_pt, expected_city=city)
        if not pt and city:
            pt = _geocode_osm_point(f"{city} {raw_norm}", bias_pt=city_pt, expected_city=city)
        if not pt and relaxed_norm and relaxed_norm.lower() != raw_norm.lower():
            rq = f"{relaxed_norm}, {city}" if (city and city.lower() not in relaxed_norm.lower()) else relaxed_norm
            pt = _geocode_osm_point(rq, bias_pt=city_pt, expected_city=city)
        if not pt and city and raw_norm.lower() != primary_q.lower():
            pt = _geocode_osm_point(raw_norm, bias_pt=city_pt, expected_city=city)
        return pt

    if city:
        if not pt1:
            pt1 = _resolve_point_with_relax(q1, norm_pk, rel_pk)
        if not pt2:
            pt2 = _resolve_point_with_relax(q2, norm_dp, rel_dp)
    else:
        # Unknown city worldwide: fetch candidate sets for both endpoints and pick most geographically coherent pair
        c1 = [(pt1[0], pt1[1], "", 20)] if pt1 else _geocode_osm_candidates(q1)
        if not c1 and rel_pk and rel_pk.lower() != norm_pk.lower():
            c1 = _geocode_osm_candidates(rel_pk)
        c2 = [(pt2[0], pt2[1], "", 20)] if pt2 else _geocode_osm_candidates(q2)
        if not c2 and rel_dp and rel_dp.lower() != norm_dp.lower():
            c2 = _geocode_osm_candidates(rel_dp)
        best_pair = None
        best_pair_score = -1e9
        for a in c1:
            for b in c2:
                dist = _haversine_km(a[0], a[1], b[0], b[1])
                if dist <= 220.0:
                    sc = (a[3] + b[3]) - (dist * 0.08)
                    if sc > best_pair_score:
                        best_pair_score = sc
                        best_pair = ((a[0], a[1]), (b[0], b[1]))
        if best_pair:
            pt1, pt2 = best_pair
        else:
            if not pt1 and c1:
                pt1 = (c1[0][0], c1[0][1])
            if not pt2 and c2:
                pt2 = (c2[0][0], c2[0][1])

    # Guard against distinct endpoints collapsing onto the same OSM pin (e.g., Barrage vs Station)
    if pt1 and pt2 and p_low != d_low and p_low not in d_low and d_low not in p_low:
        if _haversine_km(pt1[0], pt1[1], pt2[0], pt2[1]) < 0.25 and rel_dp and rel_dp.lower() != norm_dp.lower():
            rq_dp = f"{rel_dp}, {city}" if (city and city.lower() not in rel_dp.lower()) else rel_dp
            alt_pt2 = _geocode_osm_point(rq_dp, bias_pt=city_pt or pt1, expected_city=city)
            if alt_pt2 and _haversine_km(pt1[0], pt1[1], alt_pt2[0], alt_pt2[1]) >= 0.25:
                pt2 = alt_pt2

    if not pt1 or not pt2:
        miss = {"distance_km": None, "duration_mins": None, "distance_verified": False, "route_source": "unverified", "pickup_meta": gp1, "dropoff_meta": gp2, "city_meta": city_meta}
        _OSRM_ROUTE_CACHE[cache_key] = (time.time() + _MISS_CACHE_TTL_SEC, miss)
        return miss

    # Guard against wild ocean/wrong-continent mismatches when city anchor is known, while allowing inter-town district corridors up to 220km
    if city_pt and (_haversine_km(city_pt[0], city_pt[1], pt1[0], pt1[1]) > 220 or _haversine_km(city_pt[0], city_pt[1], pt2[0], pt2[1]) > 220):
        miss = {"distance_km": None, "duration_mins": None, "distance_verified": False, "route_source": "unverified", "pickup_meta": gp1, "dropoff_meta": gp2, "city_meta": city_meta}
        _OSRM_ROUTE_CACHE[cache_key] = (time.time() + _MISS_CACHE_TTL_SEC, miss)
        return miss
    if _haversine_km(pt1[0], pt1[1], pt2[0], pt2[1]) > 650:
        miss = {"distance_km": None, "duration_mins": None, "distance_verified": False, "route_source": "unverified", "pickup_meta": gp1, "dropoff_meta": gp2, "city_meta": city_meta}
        _OSRM_ROUTE_CACHE[cache_key] = (time.time() + _MISS_CACHE_TTL_SEC, miss)
        return miss

    route_src = "google_places_osrm" if used_google_pins else "osm_osrm"

    global _OSRM_DISABLED_UNTIL
    # Attempt 2: Real driving road geometry on OSRM between verified pins + calibrated urban traffic model
    if time.time() >= _OSRM_DISABLED_UNTIL:
        try:
            rurl = f"https://router.project-osrm.org/route/v1/driving/{pt1[1]},{pt1[0]};{pt2[1]},{pt2[0]}?overview=false"
            rreq = urllib.request.Request(rurl, headers={"User-Agent": "TripTicsTravelApp/2.0"})
            rdata = json.loads(urllib.request.urlopen(rreq, timeout=1.8).read().decode("utf-8"))
            routes = rdata.get("routes") or []
            if routes:
                dist_km = max(0.5, round(float(routes[0]["distance"]) / 1000.0, 1))
                free_mins = float(routes[0]["duration"]) / 60.0
                dur_mins = _estimate_urban_traffic_mins(city, dist_km, free_mins)
                val = {
                    "distance_km": dist_km,
                    "duration_mins": dur_mins,
                    "distance_verified": True,
                    "route_source": route_src,
                    "pickup_meta": gp1,
                    "dropoff_meta": gp2,
                    "city_meta": city_meta,
                }
                _OSRM_ROUTE_CACHE[cache_key] = (0, val)
                return val
        except Exception:
            _OSRM_DISABLED_UNTIL = time.time() + 120.0

    # Attempt 3: Verified pins only fallback (1.35x road detour factor)
    straight = _haversine_km(pt1[0], pt1[1], pt2[0], pt2[1])
    if straight <= 150:
        dist_km = max(0.5, round(straight * 1.35, 1))
        dur_mins = _estimate_urban_traffic_mins(city, dist_km, dist_km * 1.8)
        val = {
            "distance_km": dist_km,
            "duration_mins": dur_mins,
            "distance_verified": True,
            "route_source": f"{route_src}_geodesic",
            "pickup_meta": gp1,
            "dropoff_meta": gp2,
        }
        _OSRM_ROUTE_CACHE[cache_key] = (0, val)
        return val

    miss = {"distance_km": None, "duration_mins": None, "distance_verified": False, "route_source": "unverified", "pickup_meta": gp1, "dropoff_meta": gp2}
    _OSRM_ROUTE_CACHE[cache_key] = (time.time() + _MISS_CACHE_TTL_SEC, miss)
    return miss

# ── 1. Country Ride-Hailing Profiles ──────────────────────────────────────────
COUNTRY_RIDE_SERVICES = {
    'vietnam': {
        'country_name': 'Vietnam',
        'flag': '🇻🇳',
        'currency_code': 'VND',
        'currency_symbol': '₫',
        'services': [
            {
                'provider': 'Grab',
                'type': 'GrabBike',
                'category': 'Bike',
                'icon': '🛵',
                'base_fare': 14000,
                'per_km': 4800,
                'min_fare': 14000,
                'eta': '2-4 mins',
                'color': 'success',
                'features': '1 Seat • Quickest through city traffic',
                'app_name': 'Grab',
                'book_url': 'https://grab.onelink.me/2695613898'
            },
            {
                'provider': 'Gojek',
                'type': 'GoRide',
                'category': 'Bike',
                'icon': '🛵',
                'base_fare': 12000,
                'per_km': 4500,
                'min_fare': 12000,
                'eta': '3-5 mins',
                'color': 'success',
                'features': '1 Seat • Budget Scooter Ride',
                'app_name': 'Gojek',
                'book_url': 'https://www.gojek.com/vn/'
            },
            {
                'provider': 'Be',
                'type': 'beBike',
                'category': 'Bike',
                'icon': '🛵',
                'base_fare': 13000,
                'per_km': 4600,
                'min_fare': 13000,
                'eta': '3-6 mins',
                'color': 'warning',
                'features': '1 Seat • Popular Yellow Bike',
                'app_name': 'Be',
                'book_url': 'https://be.com.vn/'
            },
            {
                'provider': 'Grab',
                'type': 'GrabCar 4-Chỗ',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 29000,
                'per_km': 11500,
                'min_fare': 29000,
                'eta': '4-7 mins',
                'color': 'success',
                'features': '4 Seats • Air-Conditioned Comfort',
                'app_name': 'Grab',
                'book_url': 'https://grab.onelink.me/2695613898'
            },
            {
                'provider': 'Mai Linh Taxi',
                'type': 'Official Metered Cab',
                'category': 'Taxi',
                'icon': '🚕',
                'base_fare': 20000,
                'per_km': 13500,
                'min_fare': 20000,
                'eta': '5-8 mins',
                'color': 'success',
                'features': '4 Seats • Trusted National Green Taxi',
                'app_name': 'Mai Linh',
                'book_url': 'https://mailinh.vn/'
            },
            {
                'provider': 'Grab',
                'type': 'GrabCar 7-Chỗ',
                'category': 'XL',
                'icon': '🚙',
                'base_fare': 38000,
                'per_km': 15000,
                'min_fare': 38000,
                'eta': '5-9 mins',
                'color': 'dark',
                'features': '7 Seats • Spacious SUV / Group',
                'app_name': 'Grab',
                'book_url': 'https://grab.onelink.me/2695613898'
            }
        ]
    },
    'japan': {
        'country_name': 'Japan',
        'flag': '🇯🇵',
        'currency_code': 'JPY',
        'currency_symbol': '¥',
        'services': [
            {
                'provider': 'GO Taxi',
                'type': 'Standard JPN TAXI',
                'category': 'Taxi',
                'icon': '🚕',
                'base_fare': 500,
                'per_km': 360,
                'min_fare': 500,
                'eta': '3-6 mins',
                'color': 'primary',
                'features': '4 Seats • Japan #1 Taxi App • Power Sliding Doors',
                'app_name': 'GO Taxi',
                'book_url': 'https://go.mo-t.com/'
            },
            {
                'provider': 'S.RIDE',
                'type': 'Tokyo Metered Taxi',
                'category': 'Taxi',
                'icon': '🚕',
                'base_fare': 500,
                'per_km': 370,
                'min_fare': 500,
                'eta': '4-7 mins',
                'color': 'warning',
                'features': '4 Seats • One-Swipe Dispatch',
                'app_name': 'S.RIDE',
                'book_url': 'https://www.sride.jp/en/'
            },
            {
                'provider': 'DiDi Japan',
                'type': 'DiDi Taxi',
                'category': 'Taxi',
                'icon': '🚕',
                'base_fare': 480,
                'per_km': 350,
                'min_fare': 480,
                'eta': '3-7 mins',
                'color': 'danger',
                'features': '4 Seats • Partner Cabs with In-App Pay',
                'app_name': 'DiDi',
                'book_url': 'https://didimobility.co.jp/'
            },
            {
                'provider': 'Uber Japan',
                'type': 'Uber Taxi',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 520,
                'per_km': 390,
                'min_fare': 520,
                'eta': '5-8 mins',
                'color': 'dark',
                'features': '4 Seats • English-Friendly Booking',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            },
            {
                'provider': 'GO Taxi',
                'type': 'Premium Executive Alphard',
                'category': 'Premium',
                'icon': '🚘',
                'base_fare': 1200,
                'per_km': 580,
                'min_fare': 1500,
                'eta': '6-10 mins',
                'color': 'dark',
                'features': '6 Seats • Luxury Toyota Alphard Van',
                'app_name': 'GO Taxi',
                'book_url': 'https://go.mo-t.com/'
            }
        ]
    },
    'thailand': {
        'country_name': 'Thailand',
        'flag': '🇹🇭',
        'currency_code': 'THB',
        'currency_symbol': '฿',
        'services': [
            {
                'provider': 'Grab',
                'type': 'GrabBike (Win)',
                'category': 'Bike',
                'icon': '🛵',
                'base_fare': 35,
                'per_km': 6.5,
                'min_fare': 35,
                'eta': '2-5 mins',
                'color': 'success',
                'features': '1 Seat • Fast through Bangkok / Island Traffic',
                'app_name': 'Grab',
                'book_url': 'https://grab.onelink.me/2695613898'
            },
            {
                'provider': 'Local Tuk-Tuk',
                'type': 'Traditional Thai Tuk-Tuk',
                'category': 'Auto',
                'icon': '🛺',
                'base_fare': 50,
                'per_km': 9.0,
                'min_fare': 50,
                'eta': '3-6 mins',
                'color': 'warning',
                'features': '3-4 Seats • Open-Air Authentic Thai Ride',
                'app_name': 'Local Hail',
                'book_url': '#'
            },
            {
                'provider': 'Grab',
                'type': 'JustGrab / Taxi',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 45,
                'per_km': 8.5,
                'min_fare': 45,
                'eta': '4-8 mins',
                'color': 'success',
                'features': '4 Seats • Fixed Upfront Fare • AC',
                'app_name': 'Grab',
                'book_url': 'https://grab.onelink.me/2695613898'
            },
            {
                'provider': 'Bolt',
                'type': 'Bolt Economy',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 40,
                'per_km': 7.5,
                'min_fare': 40,
                'eta': '5-9 mins',
                'color': 'info',
                'features': '4 Seats • Budget-Friendly Rides in Thailand',
                'app_name': 'Bolt',
                'book_url': 'https://bolt.eu/'
            },
            {
                'provider': 'Grab',
                'type': 'GrabCar Plus',
                'category': 'Premium',
                'icon': '🚘',
                'base_fare': 85,
                'per_km': 14.0,
                'min_fare': 85,
                'eta': '6-10 mins',
                'color': 'dark',
                'features': '4 Seats • Newer Cars & Top Drivers',
                'app_name': 'Grab',
                'book_url': 'https://grab.onelink.me/2695613898'
            }
        ]
    },
    'indonesia': {
        'country_name': 'Indonesia',
        'flag': '🇮🇩',
        'currency_code': 'IDR',
        'currency_symbol': 'Rp',
        'services': [
            {
                'provider': 'Gojek',
                'type': 'GoRide',
                'category': 'Bike',
                'icon': '🛵',
                'base_fare': 9000,
                'per_km': 2800,
                'min_fare': 9000,
                'eta': '2-5 mins',
                'color': 'success',
                'features': '1 Seat • Indonesia Favorite Scooter Ride',
                'app_name': 'Gojek',
                'book_url': 'https://www.gojek.com/id-id/'
            },
            {
                'provider': 'Grab',
                'type': 'GrabBike',
                'category': 'Bike',
                'icon': '🛵',
                'base_fare': 9500,
                'per_km': 2900,
                'min_fare': 9500,
                'eta': '3-5 mins',
                'color': 'success',
                'features': '1 Seat • Island & City Transit',
                'app_name': 'Grab',
                'book_url': 'https://grab.onelink.me/2695613898'
            },
            {
                'provider': 'Gojek',
                'type': 'GoCar',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 16000,
                'per_km': 5400,
                'min_fare': 16000,
                'eta': '4-8 mins',
                'color': 'success',
                'features': '4 Seats • Air-Conditioned Comfort',
                'app_name': 'Gojek',
                'book_url': 'https://www.gojek.com/id-id/'
            },
            {
                'provider': 'Bluebird Taxi',
                'type': 'Bluebird Metered Cab',
                'category': 'Taxi',
                'icon': '🚕',
                'base_fare': 15000,
                'per_km': 5200,
                'min_fare': 15000,
                'eta': '5-9 mins',
                'color': 'primary',
                'features': '4 Seats • Most Trusted Metered Taxi in Indonesia',
                'app_name': 'MyBluebird',
                'book_url': 'https://www.bluebirdgroup.com/'
            },
            {
                'provider': 'Grab',
                'type': 'GrabCar XL',
                'category': 'XL',
                'icon': '🚙',
                'base_fare': 25000,
                'per_km': 7500,
                'min_fare': 25000,
                'eta': '5-10 mins',
                'color': 'dark',
                'features': '6 Seats • Perfect for Bali Tours & Luggage',
                'app_name': 'Grab',
                'book_url': 'https://grab.onelink.me/2695613898'
            }
        ]
    },
    'usa_canada': {
        'country_name': 'USA & North America',
        'flag': '🇺🇸',
        'currency_code': 'USD',
        'currency_symbol': '$',
        'services': [
            {
                'provider': 'Uber',
                'type': 'UberX',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 2.80,
                'per_km': 1.65,
                'min_fare': 6.00,
                'eta': '3-6 mins',
                'color': 'dark',
                'features': '4 Seats • Everyday Affordable Ride',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            },
            {
                'provider': 'Lyft',
                'type': 'Lyft Standard',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 2.65,
                'per_km': 1.60,
                'min_fare': 5.80,
                'eta': '3-7 mins',
                'color': 'danger',
                'features': '4 Seats • Reliable Rideshare',
                'app_name': 'Lyft',
                'book_url': 'https://www.lyft.com/rider'
            },
            {
                'provider': 'City Taxi',
                'type': 'Official Yellow Cab',
                'category': 'Taxi',
                'icon': '🚕',
                'base_fare': 3.25,
                'per_km': 1.85,
                'min_fare': 7.00,
                'eta': '4-8 mins',
                'color': 'warning',
                'features': '4 Seats • Iconic Licensed Metered Cab',
                'app_name': 'Curb',
                'book_url': 'https://www.gocurb.com/'
            },
            {
                'provider': 'Uber',
                'type': 'UberXL',
                'category': 'XL',
                'icon': '🚙',
                'base_fare': 4.75,
                'per_km': 2.45,
                'min_fare': 9.50,
                'eta': '4-9 mins',
                'color': 'dark',
                'features': '6 Seats • SUVs for Big Groups & Bags',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            },
            {
                'provider': 'Lyft',
                'type': 'Extra Comfort',
                'category': 'Premium',
                'icon': '🚘',
                'base_fare': 4.10,
                'per_km': 2.15,
                'min_fare': 8.50,
                'eta': '5-10 mins',
                'color': 'danger',
                'features': '4 Seats • Top Rated Drivers & Extra Legroom',
                'app_name': 'Lyft',
                'book_url': 'https://www.lyft.com/rider'
            }
        ]
    },
    'europe_uk': {
        'country_name': 'Europe & UK',
        'flag': '🇪🇺',
        'currency_code': 'EUR',
        'currency_symbol': '€',
        'services': [
            {
                'provider': 'Bolt',
                'type': 'Bolt Standard',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 2.80,
                'per_km': 1.45,
                'min_fare': 5.50,
                'eta': '3-6 mins',
                'color': 'success',
                'features': '4 Seats • Top Value Across Europe',
                'app_name': 'Bolt',
                'book_url': 'https://bolt.eu/'
            },
            {
                'provider': 'Bolt',
                'type': 'Bolt Green EV',
                'category': 'Car',
                'icon': '⚡',
                'base_fare': 3.00,
                'per_km': 1.50,
                'min_fare': 5.80,
                'eta': '4-7 mins',
                'color': 'success',
                'features': '4 Seats • 100% Zero-Emission Electric',
                'app_name': 'Bolt',
                'book_url': 'https://bolt.eu/'
            },
            {
                'provider': 'Uber',
                'type': 'UberX',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 3.20,
                'per_km': 1.60,
                'min_fare': 6.20,
                'eta': '3-7 mins',
                'color': 'dark',
                'features': '4 Seats • Available in All Major European Cities',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            },
            {
                'provider': 'Free Now',
                'type': 'Licensed City Taxi',
                'category': 'Taxi',
                'icon': '🚕',
                'base_fare': 3.50,
                'per_km': 1.75,
                'min_fare': 6.50,
                'eta': '4-8 mins',
                'color': 'danger',
                'features': '4 Seats • Professional Local City Taxi Drivers',
                'app_name': 'Free Now',
                'book_url': 'https://www.free-now.com/'
            },
            {
                'provider': 'Uber',
                'type': 'Uber Exec',
                'category': 'Premium',
                'icon': '🚘',
                'base_fare': 6.00,
                'per_km': 2.60,
                'min_fare': 12.00,
                'eta': '5-10 mins',
                'color': 'dark',
                'features': '4 Seats • Mercedes / Audi Luxury Executive Ride',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            }
        ]
    },
    'middle_east': {
        'country_name': 'Middle East & UAE',
        'flag': '🇦🇪',
        'currency_code': 'AED',
        'currency_symbol': 'د.إ',
        'services': [
            {
                'provider': 'Careem',
                'type': 'Hala Taxi (Dubai RTA)',
                'category': 'Taxi',
                'icon': '🚖',
                'base_fare': 12.0,
                'per_km': 2.25,
                'min_fare': 12.0,
                'eta': '3-6 mins',
                'color': 'success',
                'features': '4 Seats • Official Government Metered Taxi',
                'app_name': 'Careem',
                'book_url': 'https://www.careem.com/'
            },
            {
                'provider': 'Careem',
                'type': 'Careem Comfort (Lexus ES)',
                'category': 'Car',
                'icon': '🚘',
                'base_fare': 17.5,
                'per_km': 2.85,
                'min_fare': 20.0,
                'eta': '4-7 mins',
                'color': 'success',
                'features': '4 Seats • Executive Lexus Hybrid Sedan',
                'app_name': 'Careem',
                'book_url': 'https://www.careem.com/'
            },
            {
                'provider': 'Uber',
                'type': 'Uber Select',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 18.0,
                'per_km': 2.90,
                'min_fare': 20.0,
                'eta': '4-8 mins',
                'color': 'dark',
                'features': '4 Seats • Premium Sedans across Dubai / UAE',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            },
            {
                'provider': 'Careem',
                'type': 'Careem Max (Van)',
                'category': 'XL',
                'icon': '🚐',
                'base_fare': 25.0,
                'per_km': 3.50,
                'min_fare': 30.0,
                'eta': '5-9 mins',
                'color': 'success',
                'features': '6 Seats • Large Van for Families & Shopping',
                'app_name': 'Careem',
                'book_url': 'https://www.careem.com/'
            }
        ]
    },
    'singapore': {
        'country_name': 'Singapore',
        'flag': '🇸🇬',
        'currency_code': 'SGD',
        'currency_symbol': 'S$',
        'services': [
            {
                'provider': 'Grab',
                'type': 'JustGrab',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 4.5,
                'per_km': 0.90,
                'min_fare': 6.0,
                'eta': '3-5 mins',
                'color': 'success',
                'features': '4 Seats • Standard Cab / Ride across Singapore',
                'app_name': 'Grab',
                'book_url': 'https://grab.onelink.me/2695613898'
            },
            {
                'provider': 'Gojek',
                'type': 'GoCar',
                'category': 'Car',
                'icon': '🚙',
                'base_fare': 4.2,
                'per_km': 0.85,
                'min_fare': 6.0,
                'eta': '3-6 mins',
                'color': 'success',
                'features': '4 Seats • Value City Cab',
                'app_name': 'Gojek',
                'book_url': 'https://www.gojek.com/sg/'
            },
            {
                'provider': 'TADA',
                'type': 'TADA Anytime',
                'category': 'Taxi',
                'icon': '🚕',
                'base_fare': 4.0,
                'per_km': 0.82,
                'min_fare': 5.8,
                'eta': '4-7 mins',
                'color': 'primary',
                'features': '4 Seats • Zero-commission Cab & Ride App',
                'app_name': 'TADA',
                'book_url': 'https://tada.global/'
            }
        ]
    },
    'malaysia': {
        'country_name': 'Malaysia',
        'flag': '🇲🇾',
        'currency_code': 'MYR',
        'currency_symbol': 'RM',
        'services': [
            {
                'provider': 'Grab',
                'type': 'GrabCar',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 5.0,
                'per_km': 1.4,
                'min_fare': 6.0,
                'eta': '3-6 mins',
                'color': 'success',
                'features': '4 Seats • Most Popular Across Malaysia',
                'app_name': 'Grab',
                'book_url': 'https://grab.onelink.me/2695613898'
            },
            {
                'provider': 'InDrive',
                'type': 'City Ride',
                'category': 'Car',
                'icon': '🚕',
                'base_fare': 4.5,
                'per_km': 1.2,
                'min_fare': 5.0,
                'eta': '4-8 mins',
                'color': 'info',
                'features': '4 Seats • Direct Driver Quote',
                'app_name': 'InDrive',
                'book_url': 'https://indrive.com/'
            },
            {
                'provider': 'AirAsia Ride',
                'type': 'Compact / 4-Seat',
                'category': 'Car',
                'icon': '🚙',
                'base_fare': 4.8,
                'per_km': 1.35,
                'min_fare': 6.0,
                'eta': '4-8 mins',
                'color': 'danger',
                'features': '4 Seats • Airport & City Transfers',
                'app_name': 'AirAsia Move',
                'book_url': 'https://www.airasia.com/ride/'
            }
        ]
    },
    'south_korea': {
        'country_name': 'South Korea',
        'flag': '🇰🇷',
        'currency_code': 'KRW',
        'currency_symbol': '₩',
        'services': [
            {
                'provider': 'Kakao T',
                'type': 'Kakao Taxi',
                'category': 'Taxi',
                'icon': '🚖',
                'base_fare': 4800,
                'per_km': 1100,
                'min_fare': 4800,
                'eta': '2-5 mins',
                'color': 'warning',
                'features': '4 Seats • South Korea Standard Metered Taxi',
                'app_name': 'Kakao T',
                'book_url': 'https://www.kakaomobility.com/'
            },
            {
                'provider': 'Uber',
                'type': 'Uber Taxi (UT)',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 4800,
                'per_km': 1150,
                'min_fare': 4800,
                'eta': '3-6 mins',
                'color': 'dark',
                'features': '4 Seats • Works Globally with Uber App',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            }
        ]
    },
    'australia_nz': {
        'country_name': 'Australia & New Zealand',
        'flag': '🇦🇺',
        'currency_code': 'AUD',
        'currency_symbol': 'A$',
        'services': [
            {
                'provider': 'Uber',
                'type': 'UberX',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 3.5,
                'per_km': 1.45,
                'min_fare': 9.0,
                'eta': '3-6 mins',
                'color': 'dark',
                'features': '4 Seats • Most Popular Across Australia & NZ',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            },
            {
                'provider': 'DiDi',
                'type': 'DiDi Express',
                'category': 'Car',
                'icon': '🚕',
                'base_fare': 3.0,
                'per_km': 1.30,
                'min_fare': 8.0,
                'eta': '3-7 mins',
                'color': 'warning',
                'features': '4 Seats • Low-Cost City Rides',
                'app_name': 'DiDi',
                'book_url': 'https://web.didiglobal.com/'
            },
            {
                'provider': '13cabs',
                'type': 'Metered City Taxi',
                'category': 'Taxi',
                'icon': '🚖',
                'base_fare': 4.6,
                'per_km': 1.95,
                'min_fare': 10.0,
                'eta': '4-8 mins',
                'color': 'primary',
                'features': '4 Seats • Fixed Price Guarantee Option',
                'app_name': '13cabs',
                'book_url': 'https://www.13cabs.com.au/'
            },
            {
                'provider': 'Uber',
                'type': 'UberXL',
                'category': 'XL',
                'icon': '🚐',
                'base_fare': 6.0,
                'per_km': 2.25,
                'min_fare': 14.0,
                'eta': '5-9 mins',
                'color': 'dark',
                'features': '6 Seats • Large SUV / Van for Families',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            }
        ]
    },
    'international': {
        'country_name': 'Global International',
        'flag': '🌍',
        'currency_code': 'USD',
        'currency_symbol': '$',
        'services': [
            {
                'provider': 'Uber',
                'type': 'UberX',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 2.5,
                'per_km': 1.25,
                'min_fare': 5.0,
                'eta': '3-6 mins',
                'color': 'dark',
                'features': '4 Seats • Global App-Based Ride Hailing',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            },
            {
                'provider': 'Bolt',
                'type': 'Bolt Ride',
                'category': 'Car',
                'icon': '🚙',
                'base_fare': 2.2,
                'per_km': 1.10,
                'min_fare': 4.5,
                'eta': '4-7 mins',
                'color': 'success',
                'features': '4 Seats • Popular Across Europe, Africa & LatAm',
                'app_name': 'Bolt',
                'book_url': 'https://bolt.eu/'
            },
            {
                'provider': 'InDrive',
                'type': 'InDrive City Ride',
                'category': 'Taxi',
                'icon': '🚕',
                'base_fare': 2.0,
                'per_km': 1.00,
                'min_fare': 4.0,
                'eta': '4-8 mins',
                'color': 'info',
                'features': '4 Seats • Wide Town & District Coverage Worldwide',
                'app_name': 'InDrive',
                'book_url': 'https://indrive.com/'
            },
            {
                'provider': 'Uber',
                'type': 'UberXL',
                'category': 'XL',
                'icon': '🚐',
                'base_fare': 4.5,
                'per_km': 2.00,
                'min_fare': 9.0,
                'eta': '5-9 mins',
                'color': 'dark',
                'features': '6 Seats • Spacious Van / SUV for Groups',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            }
        ]
    },
    'india_goa': {
        'country_name': 'Goa, India',
        'flag': '🇮🇳',
        'currency_code': 'INR',
        'currency_symbol': '₹',
        'provider_notice': 'App-based aggregators (Uber/Ola/Rapido) have restricted or unavailable regular service in Goa. Regulated GoaMiles & Goa Licensed Taxis are shown.',
        'services': [
            {
                'provider': 'Goa Pilot Bike',
                'type': 'Pilot Motorcycle Taxi',
                'category': 'Bike',
                'icon': '🏍️',
                'base_fare': 40,
                'base_km': 1.5,
                'per_km': 15.0,
                'min_fare': 50,
                'eta': '3-6 mins',
                'color': 'warning',
                'features': '1 Seat • Official yellow-plate Goa Pilot bike taxi',
                'app_name': 'Local Hail',
                'book_url': 'https://www.goamiles.com/'
            },
            {
                'provider': 'GoaMiles',
                'type': 'Hatchback / Mini',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 120,
                'base_km': 2.0,
                'per_km': 28.0,
                'min_fare': 150,
                'eta': '5-10 mins',
                'color': 'primary',
                'features': '4 Seats • Official Goa Tourism Govt App Metered Taxi',
                'app_name': 'GoaMiles',
                'book_url': 'https://www.goamiles.com/'
            },
            {
                'provider': 'Goa Licensed Taxi',
                'type': 'AC Sedan',
                'category': 'Taxi',
                'icon': '🚕',
                'base_fare': 160,
                'base_km': 2.0,
                'per_km': 32.0,
                'min_fare': 200,
                'eta': '5-12 mins',
                'color': 'dark',
                'features': '4 Seats • Goa State Directorate of Transport Prepaid/Metered Taxi',
                'app_name': 'GoaMiles',
                'book_url': 'https://www.goamiles.com/'
            },
            {
                'provider': 'GoaMiles',
                'type': 'SUV / Innova XL',
                'category': 'XL',
                'icon': '🚐',
                'base_fare': 220,
                'base_km': 2.0,
                'per_km': 40.0,
                'min_fare': 300,
                'eta': '6-15 mins',
                'color': 'dark',
                'features': '6 Seats • Ertiga / Innova Tourist SUV across North & South Goa',
                'app_name': 'GoaMiles',
                'book_url': 'https://www.goamiles.com/'
            },
        ]
    },
    'india_hill_rural': {
        'country_name': 'India (Hill / Nature Region)',
        'flag': '🇮🇳',
        'currency_code': 'INR',
        'currency_symbol': '₹',
        'provider_notice': 'National app cabs (Uber/Ola/Rapido) generally do not operate inside hill valleys or forest reserves. Local Union Taxis, Shared Jeeps & Autos are shown with terrain-calibrated estimates.',
        'services': [
            {
                'provider': 'Local Auto',
                'type': 'Auto Rickshaw',
                'category': 'Auto',
                'icon': '🛺',
                'base_fare': 50,
                'base_km': 1.5,
                'per_km': 18.0,
                'min_fare': 60,
                'eta': '4-8 mins',
                'color': 'success',
                'features': '3 Seats • Local town & viewpoint three-wheeler',
                'app_name': 'Local Stand',
                'book_url': 'https://www.google.com/maps/search/taxi+stand'
            },
            {
                'provider': 'Local Union Cab',
                'type': 'Sedan / Dzire',
                'category': 'Car',
                'icon': '🚕',
                'base_fare': 150,
                'base_km': 2.0,
                'per_km': 22.0,
                'min_fare': 200,
                'eta': '5-12 mins',
                'color': 'primary',
                'features': '4 Seats • Hill-experienced private taxi from local stand',
                'app_name': 'Local Taxi Stand',
                'book_url': 'https://www.google.com/maps/search/taxi+stand'
            },
            {
                'provider': 'Local Shared Jeep',
                'type': 'SUV / Sumo / Bolero',
                'category': 'XL',
                'icon': '🚙',
                'base_fare': 200,
                'base_km': 2.0,
                'per_km': 26.0,
                'min_fare': 250,
                'eta': '8-15 mins',
                'color': 'dark',
                'features': '7 Seats • High-clearance ghat/forest SUV for groups',
                'app_name': 'Local Stand',
                'book_url': 'https://www.google.com/maps/search/taxi+stand'
            },
        ]
    },
    'india': {
        'country_name': 'India',
        'flag': '🇮🇳',
        'currency_code': 'INR',
        'currency_symbol': '₹',
        'services': [
            {
                'provider': 'Rapido',
                'type': 'Bike',
                'category': 'Bike',
                'icon': '🏍️',
                'base_fare': 25,
                'base_km': 1.5,
                'per_km': 7.5,
                'min_fare': 30,
                'eta': '2-4 mins',
                'color': 'warning',
                'features': '1 Seat • Quickest through traffic & narrow lanes',
                'app_name': 'Rapido',
                'book_url': 'https://rapido.bike/'
            },
            {
                'provider': 'Rapido',
                'type': 'Auto',
                'category': 'Auto',
                'icon': '🛺',
                'base_fare': 38,
                'base_km': 1.5,
                'per_km': 12.0,
                'min_fare': 45,
                'eta': '3-5 mins',
                'color': 'warning',
                'features': '3 Seats • Meter-free guaranteed auto with doorstep pickup',
                'app_name': 'Rapido',
                'book_url': 'https://rapido.bike/'
            },
            {
                'provider': 'Rapido',
                'type': 'Cab Economy',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 60,
                'base_km': 2.0,
                'per_km': 14.5,
                'min_fare': 75,
                'eta': '4-7 mins',
                'color': 'warning',
                'features': '4 Seats • Lowest fare AC hatchback ride',
                'app_name': 'Rapido',
                'book_url': 'https://rapido.bike/'
            },
            {
                'provider': 'Uber',
                'type': 'Auto',
                'category': 'Auto',
                'icon': '🛺',
                'base_fare': 40,
                'base_km': 1.5,
                'per_km': 12.5,
                'min_fare': 48,
                'eta': '3-6 mins',
                'color': 'dark',
                'features': '3 Seats • Breezy & contactless verified auto',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            },
            {
                'provider': 'Ola',
                'type': 'Auto',
                'category': 'Auto',
                'icon': '🛺',
                'base_fare': 39,
                'base_km': 1.5,
                'per_km': 12.5,
                'min_fare': 46,
                'eta': '3-6 mins',
                'color': 'success',
                'features': '3 Seats • Quick auto hailing with cashless OTP ride',
                'app_name': 'Ola',
                'book_url': 'https://book.olacabs.com/'
            },
            {
                'provider': 'Uber',
                'type': 'Go',
                'category': 'Car',
                'icon': '🚙',
                'base_fare': 60,
                'base_km': 2.0,
                'per_km': 14.5,
                'min_fare': 70,
                'eta': '4-8 mins',
                'color': 'dark',
                'features': '4 Seats • Comfortable AC compact car',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            },
            {
                'provider': 'Ola',
                'type': 'Mini',
                'category': 'Car',
                'icon': '🚗',
                'base_fare': 60,
                'base_km': 2.0,
                'per_km': 14.0,
                'min_fare': 65,
                'eta': '4-8 mins',
                'color': 'success',
                'features': '4 Seats • Everyday dependable AC hatchback',
                'app_name': 'Ola',
                'book_url': 'https://book.olacabs.com/'
            },
            {
                'provider': 'Ola',
                'type': 'Prime Sedan',
                'category': 'Premium',
                'icon': '🚘',
                'base_fare': 90,
                'base_km': 2.0,
                'per_km': 17.5,
                'min_fare': 100,
                'eta': '5-10 mins',
                'color': 'primary',
                'features': '4 Seats • Top-rated sedans & extra legroom',
                'app_name': 'Ola',
                'book_url': 'https://book.olacabs.com/'
            },
            {
                'provider': 'Uber',
                'type': 'XL',
                'category': 'XL',
                'icon': '🚐',
                'base_fare': 140,
                'base_km': 2.0,
                'per_km': 23.0,
                'min_fare': 150,
                'eta': '6-12 mins',
                'color': 'dark',
                'features': '6 Seats • Ertiga / Innova SUV for families & luggage',
                'app_name': 'Uber',
                'book_url': 'https://m.uber.com/ul/?action=setPickup'
            }
        ]
    }
}


def _has_ride_kw(loc, keywords):
    return any((k in loc) and re.search(rf"\b{re.escape(k)}\b", loc) for k in keywords)


# ── 2. Helper to Match Location to Country Profile ───────────────────────────
def detect_ride_country_key(location_str, formatted_address=None):
    """Detects appropriate ride-hailing providers for any country, state, district, city, or town worldwide."""
    combined = f"{location_str or ''} {formatted_address or ''}".strip().lower()
    if not combined:
        return 'india'

    # 1) Authoritative Google Places formattedAddress country suffix check when available
    addr_low = str(formatted_address or "").lower()
    if addr_low:
        if any(re.search(rf"\b{k}\b", addr_low) for k in ("australia", "new zealand")):
            return 'australia_nz'
        if "singapore" in addr_low:
            return 'singapore'
        if "malaysia" in addr_low:
            return 'malaysia'
        if any(re.search(rf"\b{k}\b", addr_low) for k in ("south korea", "republic of korea")):
            return 'south_korea'
        if "japan" in addr_low:
            return 'japan'
        if "vietnam" in addr_low or "việt nam" in addr_low:
            return 'vietnam'
        if "thailand" in addr_low:
            return 'thailand'
        if "indonesia" in addr_low:
            return 'indonesia'
        if any(re.search(rf"\b{k}\b", addr_low) for k in ("united states", "usa", "canada")):
            return 'usa_canada'
        if any(re.search(rf"\b{k}\b", addr_low) for k in ("united kingdom", "france", "germany", "italy", "spain", "switzerland", "netherlands", "belgium", "greece", "portugal", "austria", "ireland", "poland", "sweden", "norway", "denmark", "czech", "hungary")):
            return 'europe_uk'
        if any(re.search(rf"\b{k}\b", addr_low) for k in ("united arab emirates", "saudi arabia", "qatar", "oman", "kuwait", "bahrain", "egypt", "jordan")):
            return 'middle_east'
        if "india" in addr_low:
            if _has_ride_kw(combined, ['goa', 'panaji', 'calangute', 'baga', 'palolem', 'dudhsagar', 'madgaon', 'margao', 'vasco']):
                return 'india_goa'
            return 'india'
        return 'international'

    loc = location_str.strip().lower()

    # Check Goa & Indian Hill / Nature destinations specifically before general India
    if _has_ride_kw(loc, ['goa', 'panaji', 'calangute', 'baga', 'palolem', 'dudhsagar', 'madgaon', 'margao', 'vasco', 'anjuna', 'candolim']):
        return 'india_goa'

    csv_idx = _load_csv_dest_index()
    for dkey, dmeta in csv_idx.items():
        if _has_ride_kw(loc, [dkey]):
            st_low = dmeta.get("state", "").lower()
            tp_low = dmeta.get("type", "").lower()
            if st_low == "goa":
                return 'india_goa'
            if tp_low in ("hill", "nature") and st_low in (
                "andhra pradesh", "telangana", "tamil nadu", "karnataka", "kerala", "maharashtra",
                "rajasthan", "uttarakhand", "himachal pradesh", "gujarat", "west bengal", "odisha",
                "madhya pradesh", "jammu & kashmir", "assam", "meghalaya", "sikkim", "uttar pradesh", "punjab", "delhi"
            ):
                return 'india_hill_rural'
            break

    if _has_ride_kw(loc, [
        'araku', 'lambasingi', 'maredumilli', 'horsley hills', 'munnar', 'coorg', 'ooty', 'kodaikanal',
        'shimla', 'manali', 'leh', 'ladakh', 'spiti', 'gulmarg', 'darjeeling', 'gangtok', 'shillong',
        'cherrapunji', 'nainital', 'mussoorie', 'kutch', 'gir', 'papikondalu', 'coringa', 'talakona',
        'gandikota', 'belum', 'nallamala', 'kuntala', 'bogatha', 'laknavaram', 'lonavala', 'mahabaleshwar', 'wayanad'
    ]):
        return 'india_hill_rural'

    # 2) Explicit international regions/cities checked globally
    if _has_ride_kw(loc, ['singapore']):
        return 'singapore'
    if _has_ride_kw(loc, ['malaysia', 'kuala lumpur', 'penang', 'langkawi', 'johor']):
        return 'malaysia'
    if _has_ride_kw(loc, ['south korea', 'korea', 'seoul', 'busan', 'jeju', 'incheon']):
        return 'south_korea'
    if _has_ride_kw(loc, ['australia', 'sydney', 'melbourne', 'brisbane', 'perth', 'adelaide', 'gold coast', 'new zealand', 'auckland', 'queenstown', 'wellington']):
        return 'australia_nz'
    if _has_ride_kw(loc, ['vietnam', 'hanoi', 'ha long', 'da nang', 'ho chi minh', 'phu quoc', 'hoi an', 'nha trang', 'saigon']):
        return 'vietnam'
    if _has_ride_kw(loc, ['japan', 'tokyo', 'kyoto', 'osaka', 'sapporo', 'hiroshima', 'nara', 'yokohama', 'fukuoka', 'kobe', 'shinjuku', 'shibuya']):
        return 'japan'
    if _has_ride_kw(loc, ['thailand', 'bangkok', 'phuket', 'chiang mai', 'pattaya', 'krabi', 'koh samui']):
        return 'thailand'
    if _has_ride_kw(loc, ['indonesia', 'bali', 'ubud', 'jakarta', 'lombok', 'surabaya', 'kuta', 'seminyak']):
        return 'indonesia'
    if _has_ride_kw(loc, ['usa', 'united states', 'america', 'new york', 'los angeles', 'las vegas', 'chicago', 'san francisco', 'miami', 'hawaii', 'austin', 'san antonio', 'texas', 'california', 'seattle', 'boston', 'canada', 'toronto', 'vancouver', 'montreal', 'ottawa', 'grand canyon']):
        return 'usa_canada'
    if _has_ride_kw(loc, ['europe', 'uk', 'united kingdom', 'london', 'england', 'scotland', 'france', 'paris', 'nice', 'italy', 'rome', 'venice', 'milan', 'florence', 'germany', 'berlin', 'munich', 'spain', 'barcelona', 'madrid', 'ibiza', 'switzerland', 'swiss', 'zurich', 'zürich', 'geneva', 'interlaken', 'lucerne', 'greece', 'santorini', 'athens', 'portugal', 'lisbon', 'amsterdam', 'vienna', 'prague']):
        return 'europe_uk'
    if _has_ride_kw(loc, ['uae', 'united arab emirates', 'dubai', 'abu dhabi', 'sharjah', 'saudi', 'riyadh', 'jeddah', 'doha', 'qatar', 'oman', 'muscat', 'egypt', 'cairo']):
        return 'middle_east'
    if _has_ride_kw(loc, ['brazil', 'rio de janeiro', 'sao paulo', 'são paulo', 'mexico', 'cancun', 'argentina', 'buenos aires', 'peru', 'cusco', 'lima', 'colombia', 'chile', 'south africa', 'cape town', 'johannesburg', 'kenya', 'nairobi', 'serengeti', 'tanzania', 'morocco', 'marrakech', 'turkey', 'istanbul', 'china', 'beijing', 'shanghai', 'hong kong', 'taiwan', 'taipei']):
        return 'international'

    # 3) Explicit Indian places/keywords
    india_keywords = [
        'india', 'andhra', 'telangana', 'tamil', 'karnataka', 'kerala', 'maharashtra', 'goa', 'rajasthan', 'delhi',
        'araku', 'visakhapatnam', 'vizag', 'hyderabad', 'mumbai', 'bangalore', 'bengaluru', 'chennai', 'jaipur',
        'varanasi', 'kolkata', 'pune', 'srikakulam', 'kakinada', 'tirupati', 'vijayawada', 'munnar', 'wayanad',
        'coorg', 'mysore', 'mysuru', 'gokarna', 'manali', 'shimla', 'rishikesh', 'agra', 'amritsar', 'shirdi',
        'lonavala', 'udaipur', 'jodhpur', 'kochi', 'ooty', 'kodaikanal', 'rajahmundry', 'amalapuram', 'lambasingi',
        'simhachalam', 'iskcon', 'annavaram', 'palace', 'fort', 'temple',
    ]
    if _has_ride_kw(loc, india_keywords):
        return 'india'

    return 'india'


# ── 3. Dynamic Ride Generation Based on Pickup, Dropoff & Distance ────────────
def generate_ride_options(location, pickup="Current Location / Hotel", dropoff=None, distance_km=None, time_of_day="day"):
    """
    Generates ride & local transport options for ANY country, state, district, city, or town worldwide
    using verified road routes + city-specific tariff database (`data/city_transport_fares.json`).
    Never invents live API quotes or fabricates prices when distance is unavailable.
    """
    from utils.transport_fares import (
        calculate_mode_fare,
        is_mode_relevant_for_route,
        resolve_city_tariff_profile,
    )

    clean_pickup = (pickup or "Current Location / Hotel").strip()
    has_real_dropoff = bool(dropoff and not str(dropoff).strip().lower().startswith("top tourist spot"))
    clean_dropoff = str(dropoff).strip() if has_real_dropoff else f"Top Tourist Spot in {str(location or 'City').title()}"
    clean_tod = "night" if str(time_of_day or "day").strip().lower() == "night" else "day"

    # Compute road distance & resolve Google Place metadata FIRST so country/city/currency match any town
    route_source = "manual"
    pickup_meta = None
    dropoff_meta = None
    city_meta = None
    if distance_km is not None and float(distance_km) > 0:
        actual_distance = round(float(distance_km), 1)
        duration_mins = _estimate_urban_traffic_mins(location, actual_distance, actual_distance * 1.8)
        distance_verified = True
    else:
        rinfo = _resolve_real_road_route(location, clean_pickup, clean_dropoff)
        actual_distance = rinfo.get("distance_km")
        duration_mins = rinfo.get("duration_mins")
        distance_verified = bool(rinfo.get("distance_verified"))
        route_source = rinfo.get("route_source") or "unverified"
        pickup_meta = rinfo.get("pickup_meta")
        dropoff_meta = rinfo.get("dropoff_meta")
        city_meta = rinfo.get("city_meta")

    resolved_addr = " ".join(filter(None, [
        (city_meta or {}).get("formatted_address"),
        (dropoff_meta or {}).get("formatted_address"),
        (pickup_meta or {}).get("formatted_address"),
    ]))
    if not resolved_addr and location and str(location).strip().lower() not in ("all", "local area", ""):
        probe_loc = _geocode_google_place(str(location).strip())
        if probe_loc:
            resolved_addr = probe_loc.get("formatted_address") or ""

    inferred_city = infer_city_for_route(clean_pickup, clean_dropoff, location)
    country_key = detect_ride_country_key(f"{inferred_city} {location}".strip(), formatted_address=resolved_addr)
    profile = COUNTRY_RIDE_SERVICES.get(country_key, COUNTRY_RIDE_SERVICES['india'])

    city_tariff_profile, is_exact_city_tariff = resolve_city_tariff_profile(
        inferred_city or location,
        country_key=country_key,
    )
    service_rows = (
        city_tariff_profile.get("categories")
        if (city_tariff_profile and city_tariff_profile.get("categories"))
        else profile["services"]
    )
    tariff_city_name = (city_tariff_profile or {}).get("city") or (inferred_city or location or profile["country_name"])
    tariff_source = (city_tariff_profile or {}).get("source") or f"{profile['country_name']} Regional Ride Tariff Benchmark"
    tariff_last_updated = (city_tariff_profile or {}).get("last_updated") or "2026-12-01"
    eff_provider_notice = (city_tariff_profile or {}).get("provider_notice") or profile.get("provider_notice", "")

    currency_info = get_currency_info(f"{location} {resolved_addr}".strip())
    if profile['currency_code'] != 'INR' and currency_info.get('code') != profile['currency_code']:
        currency_info = get_currency_info(profile['country_name'])
    rate = currency_info.get('rate', 1.0)
    if profile['currency_code'] != 'INR' and (not rate or rate == 1.0):
        from utils.currency import VERIFIED_BENCHMARK_RATES
        rate = VERIFIED_BENCHMARK_RATES.get(profile['currency_code'], 0.011)

    # Pre-encode URL parameters for deep linking
    use_city_suffix = location and str(location).strip().lower() not in ("all", "local area", "india", "") and str(location).strip().lower() not in clean_pickup.lower()
    pk_q = f"{clean_pickup}, {location}" if use_city_suffix else clean_pickup
    dp_q = f"{clean_dropoff}, {location}" if (location and str(location).strip().lower() not in ("all", "local area", "india", "") and str(location).strip().lower() not in clean_dropoff.lower()) else clean_dropoff
    encoded_dropoff = urllib.parse.quote_plus(dp_q)
    encoded_pickup = urllib.parse.quote_plus(pk_q)

    if has_real_dropoff:
        pid1 = (pickup_meta or {}).get("place_id")
        pid2 = (dropoff_meta or {}).get("place_id")
        extra_pids = ""
        if pid1:
            extra_pids += f"&origin_place_id={urllib.parse.quote_plus(pid1)}"
        if pid2:
            extra_pids += f"&destination_place_id={urllib.parse.quote_plus(pid2)}"
        google_maps_url = (
            f"https://www.google.com/maps/dir/?api=1"
            f"&origin={encoded_pickup}&destination={encoded_dropoff}{extra_pids}&travelmode=driving"
        )
    else:
        google_maps_url = f"https://www.google.com/maps/search/?api=1&query={urllib.parse.quote_plus(f'cabs near {location}')}"

    has_verified_dist = bool(distance_verified and actual_distance is not None and float(actual_distance) > 0)
    city_label = (inferred_city or location or "").strip()

    rides = []
    for s in service_rows:
        if not is_mode_relevant_for_route(s, clean_pickup, clean_dropoff, location):
            continue

        normalized_item = dict(s)
        if "minimum_fare" not in normalized_item:
            normalized_item["minimum_fare"] = normalized_item.get("min_fare", normalized_item.get("base_fare", 0))
        if "per_km_fare" not in normalized_item:
            normalized_item["per_km_fare"] = normalized_item.get("per_km", 0)
        if "base_km" not in normalized_item:
            normalized_item["base_km"] = 1.5

        fare_calc = calculate_mode_fare(
            normalized_item,
            actual_distance if has_verified_dist else None,
            duration_mins if has_verified_dist else None,
            time_of_day=clean_tod,
            units_needed=1,
            has_verified_distance=has_verified_dist,
            currency_rate=rate,
            currency_code=profile['currency_code'],
            currency_symbol=profile['currency_symbol'],
            city_label=city_label,
            is_exact_city_tariff=bool(is_exact_city_tariff) if city_tariff_profile else False,
        )

        price_inr = fare_calc["estimated_total_cost"]
        local_price = fare_calc.get("estimated_total_local")
        if has_verified_dist and price_inr is not None:
            if profile['currency_code'] == 'INR':
                price_display = f"₹{fare_calc['estimated_min_fare']:,}–₹{fare_calc['estimated_max_fare']:,}"
            else:
                price_display = (
                    f"{profile['currency_symbol']}{fare_calc['estimated_min_local']:,}–"
                    f"{profile['currency_symbol']}{fare_calc['estimated_max_local']:,} (~₹{price_inr:,})"
                )
        else:
            price_display = "Price Unavailable"

        # Dynamic App Deep Link / Official Booking Redirection
        prov = str(s.get('provider') or '').lower()
        if 'uber' in prov:
            if not has_real_dropoff:
                ride_book_url = "https://m.uber.com/ul/?action=setPickup&client_id=triptics&pickup=my_location"
            elif clean_pickup.lower().startswith("current location"):
                ride_book_url = f"https://m.uber.com/ul/?action=setPickup&client_id=triptics&pickup=my_location&dropoff[formatted_address]={encoded_dropoff}"
            else:
                ride_book_url = f"https://m.uber.com/ul/?action=setPickup&client_id=triptics&pickup[formatted_address]={encoded_pickup}&dropoff[formatted_address]={encoded_dropoff}"
        elif 'rapido' in prov:
            ride_book_url = "https://rapido.bike/"
        elif 'ola' in prov:
            ride_book_url = "https://book.olacabs.com/"
        elif 'grab' in prov:
            ride_book_url = "https://grab.onelink.me/2695613898"
        elif 'careem' in prov:
            ride_book_url = "https://www.careem.com/"
        else:
            ride_book_url = s.get('book_url', 'https://m.uber.com/ul/?action=setPickup')

        vtype = s.get('vehicle_type') or s.get('type') or 'Ride'
        pax_cap = int(s.get('passenger_capacity') or (1 if 'bike' in vtype.lower() else (3 if 'auto' in vtype.lower() else (6 if 'xl' in vtype.lower() else 4))))
        lug_cap = int(s.get('luggage_capacity') if s.get('luggage_capacity') is not None else (0 if pax_cap == 1 else (1 if pax_cap <= 3 else 2)))
        tname = s.get('transport_name') or f"{s['provider']} ({vtype})"
        feat_str = s.get('features') or (
            f"{pax_cap} Seats · {lug_cap} Bags"
            + (f" · {s.get('additional_charges')}" if s.get('additional_charges') else "")
        )

        rides.append({
            'transport_name': tname,
            'provider': s['provider'],
            'type': vtype,
            'category': s['category'],
            'icon': s.get('icon', '🚕'),
            'price': price_inr,  # None when distance unavailable
            'price_inr': price_inr,
            'price_local': local_price,
            'price_display': price_display,
            'estimated_min_fare': fare_calc['estimated_min_fare'],
            'estimated_max_fare': fare_calc['estimated_max_fare'],
            'estimated_total_cost': fare_calc['estimated_total_cost'],
            'fare_range_inr': fare_calc['fare_range_inr'],
            'fare_label': fare_calc['fare_label'],
            'fare_breakdown': fare_calc['fare_breakdown'],
            'price_source': fare_calc['price_source'],
            'last_updated': fare_calc['last_updated'],
            'is_live': False,
            'pricing_state': fare_calc['pricing_state'],
            'pricing_badge': fare_calc['pricing_badge'],
            'additional_charges': s.get('additional_charges', ''),
            'night_surcharge_applied': fare_calc['night_surcharge_applied'],
            'night_surcharge_pct': fare_calc['night_surcharge_pct'],
            'passenger_capacity': pax_cap,
            'luggage_capacity': lug_cap,
            'is_rental_package': bool(s.get('is_rental_package', False)),
            'eta': s.get('eta', 'Varies'),
            'color': s.get('color', 'dark'),
            'features': feat_str,
            'app_name': s.get('app_name') or s['provider'],
            'book_url': ride_book_url,
        })

    # Sort by estimated total cost ascending (placing unavailable items last)
    rides.sort(key=lambda x: (x['price_inr'] is None, x['price_inr'] if x['price_inr'] is not None else 999999))

    return {
        'country_key': country_key,
        'country_name': profile['country_name'],
        'tariff_city': tariff_city_name,
        'is_exact_city_tariff': bool(is_exact_city_tariff),
        'tariff_source': tariff_source,
        'tariff_last_updated': tariff_last_updated,
        'time_of_day': clean_tod,
        'flag': profile['flag'],
        'currency_code': profile['currency_code'],
        'currency_symbol': profile['currency_symbol'],
        'provider_notice': eff_provider_notice,
        'pickup': clean_pickup,
        'dropoff': clean_dropoff,
        'distance_km': actual_distance,
        'duration_mins': duration_mins,
        'distance_verified': distance_verified,
        'route_source': route_source,
        'resolved_pickup': (pickup_meta or {}).get('name') or clean_pickup,
        'resolved_dropoff': (dropoff_meta or {}).get('name') or clean_dropoff,
        'google_maps_url': google_maps_url,
        'rides': rides
    }
