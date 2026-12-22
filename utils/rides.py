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
_MISS_CACHE_TTL_SEC = 600


def _haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _geocode_osm_point(query_text, bias_pt=None):
    key = str(query_text or "").strip().lower()
    if not key:
        return None
    bkey = f"{key}|{round(bias_pt[0], 1)},{round(bias_pt[1], 1)}" if bias_pt else key
    cached = _OSM_GEOCODE_CACHE.get(bkey)
    if cached is not None:
        exp_ts, val = cached
        if val is not None or time.time() < exp_ts:
            return val

    # 1) Primary: OpenStreetMap Photon geocoder (no strict 1 req/s 429 throttling)
    try:
        purl = "https://photon.komoot.io/api/?limit=3&q=" + urllib.parse.quote_plus(query_text)
        if bias_pt:
            purl += f"&lat={bias_pt[0]:.5f}&lon={bias_pt[1]:.5f}"
        preq = urllib.request.Request(purl, headers={"User-Agent": "TripTicsTravelApp/2.0 (verified-routing)"})
        pdata = json.loads(urllib.request.urlopen(preq, timeout=2.5).read().decode("utf-8"))
        feats = pdata.get("features") or []
        if bias_pt and feats:
            for feat in feats:
                coords = (feat.get("geometry") or {}).get("coordinates") or []
                if len(coords) >= 2:
                    cand = (float(coords[1]), float(coords[0]))
                    if _haversine_km(bias_pt[0], bias_pt[1], cand[0], cand[1]) <= 100:
                        _OSM_GEOCODE_CACHE[bkey] = (0, cand)
                        return cand
        if feats:
            coords = (feats[0].get("geometry") or {}).get("coordinates") or []
            if len(coords) >= 2:
                pt = (float(coords[1]), float(coords[0]))
                _OSM_GEOCODE_CACHE[bkey] = (0, pt)
                return pt
    except Exception:
        pass

    # 2) Fallback: OpenStreetMap Nominatim geocoder
    try:
        url = "https://nominatim.openstreetmap.org/search?format=json&limit=1&q=" + urllib.parse.quote_plus(query_text)
        req = urllib.request.Request(url, headers={"User-Agent": "TripTicsTravelApp/2.0 (verified-routing)"})
        res = json.loads(urllib.request.urlopen(req, timeout=2.5).read().decode("utf-8"))
        if res:
            pt = (float(res[0]["lat"]), float(res[0]["lon"]))
            _OSM_GEOCODE_CACHE[bkey] = (0, pt)
            return pt
    except Exception:
        pass

    _OSM_GEOCODE_CACHE[bkey] = (time.time() + _MISS_CACHE_TTL_SEC, None)
    return None


def _resolve_real_road_route(location, clean_pickup, clean_dropoff):
    """Computes genuine road distance & realistic traffic duration via OpenStreetMap + OSRM."""
    p_low = clean_pickup.lower()
    d_low = clean_dropoff.lower()
    if not clean_pickup or not clean_dropoff or p_low.startswith("current location") or d_low.startswith("top tourist spot"):
        return None, None, False
    if p_low == d_low:
        return 0.5, 5, True

    city = str(location or "").strip()
    if city.lower() in ("all", "local area", ""):
        city = ""

    cache_key = f"{city.lower()}|{p_low}|{d_low}"
    rcached = _OSRM_ROUTE_CACHE.get(cache_key)
    if rcached is not None:
        exp_ts, val = rcached
        if val[2] or time.time() < exp_ts:
            return val

    city_pt = _geocode_osm_point(city) if city else None
    q1 = f"{clean_pickup}, {city}" if (city and city.lower() not in p_low) else clean_pickup
    q2 = f"{clean_dropoff}, {city}" if (city and city.lower() not in d_low) else clean_dropoff

    pt1 = _geocode_osm_point(q1, bias_pt=city_pt)
    if not pt1 and city:
        cand1 = _geocode_osm_point(clean_pickup, bias_pt=city_pt)
        if cand1 and (not city_pt or _haversine_km(city_pt[0], city_pt[1], cand1[0], cand1[1]) <= 80):
            pt1 = cand1

    pt2 = _geocode_osm_point(q2, bias_pt=city_pt)
    if not pt2 and city:
        cand2 = _geocode_osm_point(clean_dropoff, bias_pt=city_pt)
        if cand2 and (not city_pt or _haversine_km(city_pt[0], city_pt[1], cand2[0], cand2[1]) <= 80):
            pt2 = cand2

    if not pt1 or not pt2:
        _OSRM_ROUTE_CACHE[cache_key] = (time.time() + _MISS_CACHE_TTL_SEC, (None, None, False))
        return None, None, False

    if city_pt and (_haversine_km(city_pt[0], city_pt[1], pt1[0], pt1[1]) > 100 or _haversine_km(city_pt[0], city_pt[1], pt2[0], pt2[1]) > 100):
        _OSRM_ROUTE_CACHE[cache_key] = (time.time() + _MISS_CACHE_TTL_SEC, (None, None, False))
        return None, None, False

    # Query OSRM real driving distance
    try:
        rurl = f"https://router.project-osrm.org/route/v1/driving/{pt1[1]},{pt1[0]};{pt2[1]},{pt2[0]}?overview=false"
        rreq = urllib.request.Request(rurl, headers={"User-Agent": "TripTicsTravelApp/2.0"})
        rdata = json.loads(urllib.request.urlopen(rreq, timeout=2.5).read().decode("utf-8"))
        routes = rdata.get("routes") or []
        if routes:
            dist_km = max(0.5, round(float(routes[0]["distance"]) / 1000.0, 1))
            free_mins = float(routes[0]["duration"]) / 60.0
            # Account for urban Indian traffic & pickup buffer cleanly
            dur_mins = max(6, int(round(free_mins * 1.4 + 3)))
            val = (dist_km, dur_mins, True)
            _OSRM_ROUTE_CACHE[cache_key] = (0, val)
            return val
    except Exception:
        pass

    # If OSRM timed out but both real coordinates resolved, apply standard 1.35x road detour over geodesic
    straight = _haversine_km(pt1[0], pt1[1], pt2[0], pt2[1])
    if straight <= 150:
        dist_km = max(0.5, round(straight * 1.35, 1))
        dur_mins = max(6, int(round(dist_km * 2.2 + 3)))
        val = (dist_km, dur_mins, True)
        _OSRM_ROUTE_CACHE[cache_key] = (0, val)
        return val

    _OSRM_ROUTE_CACHE[cache_key] = (time.time() + _MISS_CACHE_TTL_SEC, (None, None, False))
    return None, None, False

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
def detect_ride_country_key(location_str):
    if not location_str:
        return 'india'

    loc = location_str.strip().lower()

    # Check explicit Indian locations first so Indian towns/landmarks never misroute
    india_keywords = [
        'india', 'andhra', 'telangana', 'tamil', 'karnataka', 'kerala', 'maharashtra', 'goa', 'rajasthan', 'delhi',
        'araku', 'visakhapatnam', 'vizag', 'hyderabad', 'mumbai', 'bangalore', 'bengaluru', 'chennai', 'jaipur',
        'varanasi', 'kolkata', 'pune', 'srikakulam', 'kakinada', 'tirupati', 'vijayawada', 'munnar', 'wayanad',
        'coorg', 'mysore', 'mysuru', 'gokarna', 'manali', 'shimla', 'rishikesh', 'agra', 'amritsar', 'shirdi',
        'lonavala', 'udaipur', 'jodhpur', 'kochi', 'ooty', 'kodaikanal', 'rajahmundry', 'amalapuram', 'lambasingi',
        'iskcon', 'annavaram', 'palace', 'fort', 'temple',
    ]
    if _has_ride_kw(loc, india_keywords):
        return 'india'

    # Vietnam check
    vietnam_keywords = ['vietnam', 'hanoi', 'ha long', 'da nang', 'ho chi minh', 'phu quoc', 'hoi an', 'nha trang', 'saigon']
    if _has_ride_kw(loc, vietnam_keywords):
        return 'vietnam'

    # Japan check
    japan_keywords = ['japan', 'tokyo', 'kyoto', 'osaka', 'sapporo', 'hiroshima', 'nara', 'yokohama', 'fukuoka', 'kobe', 'shinjuku']
    if _has_ride_kw(loc, japan_keywords):
        return 'japan'

    # Thailand check
    thai_keywords = ['thailand', 'bangkok', 'phuket', 'chiang mai', 'pattaya', 'krabi', 'koh samui']
    if _has_ride_kw(loc, thai_keywords):
        return 'thailand'

    # Indonesia check
    indo_keywords = ['indonesia', 'bali', 'ubud', 'jakarta', 'lombok', 'surabaya', 'kuta', 'seminyak']
    if _has_ride_kw(loc, indo_keywords):
        return 'indonesia'

    # USA & Canada check
    us_keywords = ['usa', 'united states', 'america', 'new york', 'los angeles', 'las vegas', 'chicago', 'san francisco', 'miami', 'hawaii', 'canada', 'toronto', 'vancouver']
    if _has_ride_kw(loc, us_keywords):
        return 'usa_canada'

    # Europe & UK check
    eu_keywords = ['europe', 'uk', 'united kingdom', 'london', 'england', 'scotland', 'france', 'paris', 'nice', 'italy', 'rome', 'venice', 'germany', 'berlin', 'spain', 'barcelona', 'switzerland', 'swiss', 'zurich', 'greece', 'santorini', 'athens']
    if _has_ride_kw(loc, eu_keywords):
        return 'europe_uk'

    # UAE & Middle East check
    me_keywords = ['uae', 'united arab emirates', 'dubai', 'abu dhabi', 'sharjah', 'saudi', 'riyadh', 'doha', 'qatar', 'egypt', 'cairo']
    if _has_ride_kw(loc, me_keywords):
        return 'middle_east'

    return 'india'


# ── 3. Dynamic Ride Generation Based on Pickup, Dropoff & Distance ────────────
def generate_ride_options(location, pickup="Current Location / Hotel", dropoff=None, distance_km=None):
    """
    Generates realistic ride options for that country based on pickup location, 
    chosen tourist destination / famous spot, and calculated distance.
    """
    country_key = detect_ride_country_key(location)
    profile = COUNTRY_RIDE_SERVICES.get(country_key, COUNTRY_RIDE_SERVICES['india'])
    
    currency_info = get_currency_info(location)
    rate = currency_info.get('rate', 1.0)
    
    clean_pickup = (pickup or "Current Location / Hotel").strip()
    has_real_dropoff = bool(dropoff and not str(dropoff).strip().lower().startswith("top tourist spot"))
    clean_dropoff = str(dropoff).strip() if has_real_dropoff else f"Top Tourist Spot in {location.title()}"

    # Pre-encode URL parameters for deep linking
    encoded_dropoff = urllib.parse.quote_plus(f"{clean_dropoff}, {location}")
    encoded_pickup = urllib.parse.quote_plus(f"{clean_pickup}, {location}")
    if has_real_dropoff:
        google_maps_url = f"https://www.google.com/maps/dir/?api=1&origin={encoded_pickup}&destination={encoded_dropoff}&travelmode=driving"
    else:
        google_maps_url = f"https://www.google.com/maps/search/?api=1&query={urllib.parse.quote_plus(f'cabs near {location}')}"

    # Compute genuine road distance via OpenStreetMap Nominatim + OSRM (never fabricate MD5 fake distances)
    if distance_km is not None and float(distance_km) > 0:
        actual_distance = round(float(distance_km), 1)
        duration_mins = max(5, int(actual_distance * 2.2 + 3))
        distance_verified = True
    else:
        actual_distance, duration_mins, distance_verified = _resolve_real_road_route(location, clean_pickup, clean_dropoff)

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
        'google_maps_url': google_maps_url,
        'rides': rides
    }
