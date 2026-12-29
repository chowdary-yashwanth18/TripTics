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
            _GOOGLE_PLACES_DISABLED_UNTIL = time.time() + 600.0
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


def _geocode_osm_point(query_text, bias_pt=None, max_dist_km=95.0):
    key = str(query_text or "").strip().lower()
    if not key:
        return None
    bkey = f"{key}|{round(bias_pt[0], 1)},{round(bias_pt[1], 1)}" if bias_pt else key
    cached = _OSM_GEOCODE_CACHE.get(bkey)
    if cached is not None:
        exp_ts, val = cached
        if val is not None or time.time() < exp_ts:
            return val

    global _PHOTON_DISABLED_UNTIL, _NOMINATIM_DISABLED_UNTIL
    # 1) Primary: OpenStreetMap Photon geocoder (no strict 1 req/s 429 throttling)
    if time.time() >= _PHOTON_DISABLED_UNTIL:
        try:
            purl = "https://photon.komoot.io/api/?limit=5&q=" + urllib.parse.quote_plus(query_text)
            if bias_pt:
                purl += f"&lat={bias_pt[0]:.5f}&lon={bias_pt[1]:.5f}"
            preq = urllib.request.Request(purl, headers={"User-Agent": "TripTicsTravelApp/2.0 (verified-routing)"})
            pdata = json.loads(urllib.request.urlopen(preq, timeout=1.8).read().decode("utf-8"))
            feats = pdata.get("features") or []
            for feat in feats:
                coords = (feat.get("geometry") or {}).get("coordinates") or []
                if len(coords) >= 2:
                    cand = (float(coords[1]), float(coords[0]))
                    if bias_pt and _haversine_km(bias_pt[0], bias_pt[1], cand[0], cand[1]) > max_dist_km:
                        continue
                    _OSM_GEOCODE_CACHE[bkey] = (0, cand)
                    return cand
        except Exception:
            _PHOTON_DISABLED_UNTIL = time.time() + 120.0

    # 2) Fallback: OpenStreetMap Nominatim geocoder (strictly bounded when bias_pt is known)
    if time.time() >= _NOMINATIM_DISABLED_UNTIL:
        try:
            url = "https://nominatim.openstreetmap.org/search?format=json&limit=3&q=" + urllib.parse.quote_plus(query_text)
            req = urllib.request.Request(url, headers={"User-Agent": "TripTicsTravelApp/2.0 (verified-routing)"})
            res = json.loads(urllib.request.urlopen(req, timeout=1.8).read().decode("utf-8"))
            for item in (res or []):
                pt = (float(item["lat"]), float(item["lon"]))
                if bias_pt and _haversine_km(bias_pt[0], bias_pt[1], pt[0], pt[1]) > max_dist_km:
                    continue
                _OSM_GEOCODE_CACHE[bkey] = (0, pt)
                return pt
        except Exception:
            _NOMINATIM_DISABLED_UNTIL = time.time() + 120.0

    _OSM_GEOCODE_CACHE[bkey] = (time.time() + _MISS_CACHE_TTL_SEC, None)
    return None


def _resolve_real_road_route(location, clean_pickup, clean_dropoff):
    """
    Resolves road distance & travel time checking Google first:
      1) Google Routes API v2 (TRAFFIC_AWARE) when enabled/authorized
      2) Google Places API (New) exact pickup/dropoff coordinates + OSRM driving road path + urban traffic model
      3) Bounded OpenStreetMap (Photon/Nominatim) + OSRM fallback
    Returns dict: {distance_km, duration_mins, distance_verified, route_source, pickup_meta, dropoff_meta}
    """
    p_low = clean_pickup.lower()
    d_low = clean_dropoff.lower()
    if not clean_pickup or not clean_dropoff or p_low.startswith("current location") or d_low.startswith("top tourist spot"):
        return {"distance_km": None, "duration_mins": None, "distance_verified": False, "route_source": "unverified"}
    if p_low == d_low:
        return {"distance_km": 0.5, "duration_mins": 5, "distance_verified": True, "route_source": "exact_same"}

    city = str(location or "").strip()
    c_low = city.lower()
    is_broad = c_low in _BROAD_REGION_TOKENS
    if c_low in ("all", "local area", "") or c_low == p_low or c_low == d_low:
        city = ""
        c_low = ""

    cache_key = f"{c_low}|{p_low}|{d_low}"
    rcached = _OSRM_ROUTE_CACHE.get(cache_key)
    if rcached is not None:
        exp_ts, val = rcached
        if val.get("distance_verified") or time.time() < exp_ts:
            return val

    # Resolve city anchor center only for specific towns/cities (never lock a whole country or state to a 140km circle)
    city_meta = _geocode_google_place(city) if city else None
    city_pt = None if (not city or is_broad) else (
        (city_meta["lat"], city_meta["lon"]) if city_meta else _geocode_osm_point(city)
    )

    q1 = f"{clean_pickup}, {city}" if (city and city.lower() not in p_low) else clean_pickup
    q2 = f"{clean_dropoff}, {city}" if (city and city.lower() not in d_low) else clean_dropoff

    # Resolve Pickup & Dropoff via Google Places API (New) first for true Google pin coordinates anywhere in the world
    gp1 = _geocode_google_place(q1, bias_pt=city_pt) or (
        _geocode_google_place(f"{city} {clean_pickup}", bias_pt=city_pt) if city else None
    ) or (
        _geocode_google_place(clean_pickup, bias_pt=city_pt) if city else None
    )
    gp2 = _geocode_google_place(q2, bias_pt=city_pt) or (
        _geocode_google_place(f"{city} {clean_dropoff}", bias_pt=city_pt) if city else None
    ) or (
        _geocode_google_place(clean_dropoff, bias_pt=city_pt) if city else None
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
    if not pt1:
        pt1 = _geocode_osm_point(q1, bias_pt=city_pt) or (
            _geocode_osm_point(f"{city} {clean_pickup}", bias_pt=city_pt) if city else None
        ) or (
            _geocode_osm_point(clean_pickup, bias_pt=city_pt) if city else None
        )
    if not pt2:
        pt2 = _geocode_osm_point(q2, bias_pt=city_pt) or (
            _geocode_osm_point(f"{city} {clean_dropoff}", bias_pt=city_pt) if city else None
        ) or (
            _geocode_osm_point(clean_dropoff, bias_pt=city_pt) if city else None
        )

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
                'base_fare': 20,
                'base_km': 1.5,
                'per_km': 6.5,
                'min_fare': 25,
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
                'base_fare': 30,
                'base_km': 1.5,
                'per_km': 11.5,
                'min_fare': 35,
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
                'base_fare': 50,
                'base_km': 2.0,
                'per_km': 13.5,
                'min_fare': 60,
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
                'base_fare': 32,
                'base_km': 1.5,
                'per_km': 12.0,
                'min_fare': 35,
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
                'base_fare': 30,
                'base_km': 1.5,
                'per_km': 12.0,
                'min_fare': 35,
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
    return any(re.search(rf"\b{re.escape(k)}\b", loc) for k in keywords)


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
            return 'india'
        return 'international'

    loc = location_str.strip().lower()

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
def generate_ride_options(location, pickup="Current Location / Hotel", dropoff=None, distance_km=None):
    """
    Generates ride options for ANY country, state, district, city, or town worldwide based on
    pickup location, dropoff destination, and Google-verified coordinates & road route.
    """
    clean_pickup = (pickup or "Current Location / Hotel").strip()
    has_real_dropoff = bool(dropoff and not str(dropoff).strip().lower().startswith("top tourist spot"))
    clean_dropoff = str(dropoff).strip() if has_real_dropoff else f"Top Tourist Spot in {str(location or 'City').title()}"

    # Compute road distance & resolve Google Place metadata FIRST so country/currency match any worldwide town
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

    country_key = detect_ride_country_key(location, formatted_address=resolved_addr)
    profile = COUNTRY_RIDE_SERVICES.get(country_key, COUNTRY_RIDE_SERVICES['india'])

    currency_info = get_currency_info(f"{location} {resolved_addr}".strip())
    rate = currency_info.get('rate', 1.0)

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

    calc_distance = actual_distance if actual_distance is not None else 8.0

    rides = []
    for s in profile['services']:
        # Compute relative tier ordering internally; live fares vary by real-time surge & traffic
        base_km = s.get('base_km', 1.5)
        if calc_distance <= base_km:
            raw_fare = s['base_fare']
        else:
            raw_fare = s['base_fare'] + (s['per_km'] * (calc_distance - base_km))
        local_price = max(s['min_fare'], int(round(raw_fare)))

        # Convert to INR for comparison if foreign currency
        if profile['currency_code'] == 'INR':
            price_inr = local_price
            price_display = f"₹{price_inr}"
        else:
            price_inr = max(40, int(round(local_price / rate)))
            price_display = f"₹{price_inr} ({profile['currency_symbol']}{local_price:,})"

        # Dynamic App Deep Link / Official Booking Redirection
        prov = s.get('provider', '').lower()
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

        rides.append({
            'provider': s['provider'],
            'type': s['type'],
            'category': s['category'],
            'icon': s['icon'],
            'price': price_inr, # Keeps backward compatibility for templates expecting .price
            'price_inr': price_inr,
            'price_local': local_price,
            'price_display': price_display,
            'eta': s['eta'],
            'color': s['color'],
            'features': s['features'],
            'app_name': s['app_name'],
            'book_url': ride_book_url
        })

    # Sort by price ascending
    rides.sort(key=lambda x: x['price_inr'])

    return {
        'country_name': profile['country_name'],
        'flag': profile['flag'],
        'currency_code': profile['currency_code'],
        'currency_symbol': profile['currency_symbol'],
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
