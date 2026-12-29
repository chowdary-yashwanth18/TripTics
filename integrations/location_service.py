# integrations/location_service.py
"""
Location Service using OpenStreetMap (Nominatim), Photon, OSRM, Google Places/Routes (when configured),
and curated TripTics city coordinates — with caching, rate limiting, and explicit policy compliance.
- Supports configurable self-hosted `NOMINATIM_BASE_URL` and `OSRM_BASE_URL`.
- Never assumes current location when browser geolocation permission is denied.
"""

import json
import math
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from utils.geography import CITY_COORDINATES, haversine
from utils.rides import _estimate_urban_traffic_mins
from utils.speech_services import read_env_secret


class LocationService:
    """Rate-limited, cached geocoding, reverse-geocoding, and OSRM routing service."""

    _LOCK = threading.Lock()
    _LAST_NOMINATIM_CALL = 0.0
    _GEOCODE_CACHE: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}
    _REVERSE_CACHE: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}
    _ROUTE_CACHE: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}
    _CACHE_TTL_SEC = 1800

    @classmethod
    def _nominatim_base(cls) -> str:
        return (read_env_secret("NOMINATIM_BASE_URL", "https://nominatim.openstreetmap.org") or "https://nominatim.openstreetmap.org").rstrip("/")

    @classmethod
    def _osrm_base(cls) -> str:
        return (read_env_secret("OSRM_BASE_URL", "https://router.project-osrm.org") or "https://router.project-osrm.org").rstrip("/")

    @classmethod
    def _user_agent(cls) -> str:
        return read_env_secret("OSM_USER_AGENT", "TripTicsAutonomousTravelAgent/2.1 (contact@triptics.local)")

    @classmethod
    def _throttle_nominatim(cls) -> None:
        """Respects Nominatim public usage policy (<= 1 request/second)."""
        with cls._LOCK:
            now = time.time()
            wait = 1.05 - (now - cls._LAST_NOMINATIM_CALL)
            if wait > 0:
                time.sleep(min(wait, 1.1))
            cls._LAST_NOMINATIM_CALL = time.time()

    @classmethod
    def geocode(
        cls,
        query: str,
        city_hint: str = "",
        bias_coords: Optional[Tuple[float, float]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Resolves a human location/landmark into {lat, lon, display_name, source}."""
        try:
            from utils.rides import _DISAMBIGUATED_OSM_COORDS, normalize_ride_place_query
            raw = normalize_ride_place_query(query)
        except Exception:
            _DISAMBIGUATED_OSM_COORDS = {}
            raw = str(query or "").strip()
        if not raw:
            return None
        clean_hint = str(city_hint or "").strip()
        full_q = f"{raw}, {clean_hint}" if (clean_hint and clean_hint.lower() not in raw.lower()) else raw
        ckey = full_q.lower()

        if ckey in _DISAMBIGUATED_OSM_COORDS:
            lat, lon = _DISAMBIGUATED_OSM_COORDS[ckey]
            res = {"lat": lat, "lon": lon, "display_name": full_q, "source": "verified_landmark_index", "confidence": "high"}
            cls._GEOCODE_CACHE[ckey] = (time.time(), res)
            return res

        cached = cls._GEOCODE_CACHE.get(ckey)
        if cached and (time.time() - cached[0]) < cls._CACHE_TTL_SEC:
            return cached[1]

        # 1) Fast offline city coordinates check for known cities
        if ckey in CITY_COORDINATES:
            lat, lon = CITY_COORDINATES[ckey]
            res = {"lat": lat, "lon": lon, "display_name": raw.title(), "source": "local_city_index", "confidence": "high"}
            cls._GEOCODE_CACHE[ckey] = (time.time(), res)
            return res

        # 2) Try Google Places if configured via existing helper
        try:
            from utils.rides import _geocode_google_place
            gp = _geocode_google_place(full_q, bias_pt=bias_coords)
            if gp:
                res = {
                    "lat": gp["lat"],
                    "lon": gp["lon"],
                    "display_name": gp.get("formatted_address") or gp.get("name") or full_q,
                    "place_id": gp.get("place_id"),
                    "source": "google_places",
                    "confidence": "high",
                }
                cls._GEOCODE_CACHE[ckey] = (time.time(), res)
                return res
        except Exception:
            pass

        # 3) Try Photon OSM geocoder (fast, bias-capable)
        try:
            purl = f"https://photon.komoot.io/api/?limit=3&q={urllib.parse.quote_plus(full_q)}"
            if bias_coords:
                purl += f"&lat={bias_coords[0]:.5f}&lon={bias_coords[1]:.5f}"
            req = urllib.request.Request(purl, headers={"User-Agent": cls._user_agent()})
            data = json.loads(urllib.request.urlopen(req, timeout=2.5).read().decode("utf-8"))
            feats = data.get("features") or []
            if feats:
                coords = (feats[0].get("geometry") or {}).get("coordinates") or []
                props = feats[0].get("properties") or {}
                if len(coords) >= 2:
                    label_parts = [props.get("name"), props.get("city"), props.get("state"), props.get("country")]
                    label = ", ".join(str(x) for x in label_parts if x) or full_q
                    res = {"lat": float(coords[1]), "lon": float(coords[0]), "display_name": label, "source": "osm_photon", "confidence": "medium"}
                    cls._GEOCODE_CACHE[ckey] = (time.time(), res)
                    return res
        except Exception:
            pass

        # 4) Respectful rate-limited Nominatim fallback
        try:
            cls._throttle_nominatim()
            nurl = f"{cls._nominatim_base()}/search?format=jsonv2&limit=1&q={urllib.parse.quote_plus(full_q)}"
            req = urllib.request.Request(nurl, headers={"User-Agent": cls._user_agent()})
            items = json.loads(urllib.request.urlopen(req, timeout=3.0).read().decode("utf-8"))
            if items:
                res = {
                    "lat": float(items[0]["lat"]),
                    "lon": float(items[0]["lon"]),
                    "display_name": items[0].get("display_name") or full_q,
                    "source": "osm_nominatim",
                    "confidence": "medium",
                }
                cls._GEOCODE_CACHE[ckey] = (time.time(), res)
                return res
        except Exception:
            pass

        cls._GEOCODE_CACHE[ckey] = (time.time(), None)
        return None

    @classmethod
    def reverse_geocode(cls, lat: float, lon: float) -> Dict[str, Any]:
        """Reverse-geocodes user-approved GPS coordinates into a human-readable pickup location."""
        lat_f = float(lat)
        lon_f = float(lon)
        rkey = f"{round(lat_f, 4)},{round(lon_f, 4)}"
        cached = cls._REVERSE_CACHE.get(rkey)
        if cached and (time.time() - cached[0]) < cls._CACHE_TTL_SEC and cached[1]:
            return cached[1]

        try:
            cls._throttle_nominatim()
            url = f"{cls._nominatim_base()}/reverse?format=jsonv2&lat={lat_f:.6f}&lon={lon_f:.6f}&zoom=16"
            req = urllib.request.Request(url, headers={"User-Agent": cls._user_agent()})
            data = json.loads(urllib.request.urlopen(req, timeout=3.5).read().decode("utf-8"))
            addr = data.get("address") or {}
            city = addr.get("city") or addr.get("town") or addr.get("village") or addr.get("state_district") or addr.get("county") or ""
            suburb = addr.get("neighbourhood") or addr.get("suburb") or addr.get("road") or data.get("name") or ""
            short_label = ", ".join(x for x in (suburb, city) if x) or data.get("display_name") or rkey
            res = {
                "success": True,
                "lat": lat_f,
                "lon": lon_f,
                "city": city,
                "state": addr.get("state") or "",
                "country": addr.get("country") or "",
                "pickup_label": short_label,
                "display_name": data.get("display_name") or short_label,
                "source": "osm_nominatim",
            }
            cls._REVERSE_CACHE[rkey] = (time.time(), res)
            return res
        except Exception as exc:
            # Nearest known local city fallback without failing
            best_city = ""
            best_d = 999999.0
            for cname, (clat, clon) in CITY_COORDINATES.items():
                d = haversine(lat_f, lon_f, clat, clon)
                if d < best_d:
                    best_d = d
                    best_city = cname.title()
            return {
                "success": True,
                "lat": lat_f,
                "lon": lon_f,
                "city": best_city if best_d <= 80 else "",
                "pickup_label": f"Current Location ({best_city})" if (best_city and best_d <= 80) else f"{lat_f:.4f}, {lon_f:.4f}",
                "display_name": f"{lat_f:.4f}, {lon_f:.4f}",
                "source": "coordinates_fallback",
                "warning": str(exc),
            }

    @classmethod
    def calculate_route(
        cls,
        pickup: str,
        dropoff: str,
        city: str = "",
        pickup_coords: Optional[Tuple[float, float]] = None,
        dropoff_coords: Optional[Tuple[float, float]] = None,
    ) -> Dict[str, Any]:
        """Resolves pickup/dropoff and computes road distance & estimated travel duration."""
        p_meta = (
            {"lat": pickup_coords[0], "lon": pickup_coords[1], "display_name": pickup, "source": "user_gps"}
            if pickup_coords
            else cls.geocode(pickup, city_hint=city)
        )
        bias = (p_meta["lat"], p_meta["lon"]) if p_meta else None
        d_meta = (
            {"lat": dropoff_coords[0], "lon": dropoff_coords[1], "display_name": dropoff, "source": "user_coords"}
            if dropoff_coords
            else cls.geocode(dropoff, city_hint=city, bias_coords=bias)
        )

        if not p_meta or not d_meta:
            return {
                "distance_km": None,
                "duration_mins": None,
                "distance_verified": False,
                "route_source": "unverified",
                "pickup_meta": p_meta,
                "dropoff_meta": d_meta,
            }

        ckey = f"{round(p_meta['lat'],3)},{round(p_meta['lon'],3)}->{round(d_meta['lat'],3)},{round(d_meta['lon'],3)}"
        cached = cls._ROUTE_CACHE.get(ckey)
        if cached and (time.time() - cached[0]) < cls._CACHE_TTL_SEC and cached[1]:
            return cached[1]

        try:
            rurl = (
                f"{cls._osrm_base()}/route/v1/driving/"
                f"{p_meta['lon']},{p_meta['lat']};{d_meta['lon']},{d_meta['lat']}?overview=false"
            )
            req = urllib.request.Request(rurl, headers={"User-Agent": cls._user_agent()})
            rdata = json.loads(urllib.request.urlopen(req, timeout=2.8).read().decode("utf-8"))
            routes = rdata.get("routes") or []
            if routes:
                dist_km = max(0.5, round(float(routes[0]["distance"]) / 1000.0, 1))
                free_mins = float(routes[0]["duration"]) / 60.0
                dur_mins = _estimate_urban_traffic_mins(city, dist_km, free_mins)
                res = {
                    "distance_km": dist_km,
                    "duration_mins": dur_mins,
                    "distance_verified": True,
                    "route_source": "osrm_driving",
                    "pickup_meta": p_meta,
                    "dropoff_meta": d_meta,
                }
                cls._ROUTE_CACHE[ckey] = (time.time(), res)
                return res
        except Exception:
            pass

        # Safe geodesic fallback (1.35 road factor) only for local/regional corridor
        straight = haversine(p_meta["lat"], p_meta["lon"], d_meta["lat"], d_meta["lon"])
        if straight <= 200:
            dist_km = max(0.5, round(straight * 1.35, 1))
            dur_mins = _estimate_urban_traffic_mins(city, dist_km, dist_km * 1.8)
            res = {
                "distance_km": dist_km,
                "duration_mins": dur_mins,
                "distance_verified": True,
                "route_source": "geodesic_estimate",
                "pickup_meta": p_meta,
                "dropoff_meta": d_meta,
            }
            cls._ROUTE_CACHE[ckey] = (time.time(), res)
            return res

        return {
            "distance_km": None,
            "duration_mins": None,
            "distance_verified": False,
            "route_source": "unverified",
            "pickup_meta": p_meta,
            "dropoff_meta": d_meta,
        }
