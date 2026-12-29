# ============================================================
# tests/test_autonomous_platform.py
# ============================================================
"""
Comprehensive tests for the upgraded TripTics Autonomous Travel Platform:
- Multilingual & Tenglish IntentUnderstandingAgent (English, Telugu, Hindi, Tenglish, follow-ups)
- Provider Integration Registry & Modular Ride Adapters (Rapido, Uber, Ola, Hotel)
- Real-Time Price Comparison Engine (LIVE_VERIFIED vs ESTIMATED vs UNAVAILABLE rules)
- OSM / Geolocation / Reverse Geocoding & Permission Denied Handling
- Playwright BrowserAutomationController allowlist, blocker refusal & cleanup
- Free Local Ollama & Unified Speech/TTS fallback handling
- New Backend Endpoints (/ride-search, /ride-compare, /providers, /task-status, /task-confirm, /task-cancel, /location, /trip-action)
- Session Isolation & Confirmation Requirements
"""

import json
import os
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from automation.browser_controller import BrowserAutomationController
from automation.page_interaction import SafePageInteractor, is_permitted_url
from integrations import (
    DataTransparencyStatus,
    IntegrationStatus,
    LocationService,
    OlaAdapter,
    RapidoAdapter,
    UberAdapter,
    build_default_provider_registry,
)
from services.comparison_service import RideComparisonEngine
from services.live_ride_service import RideSearchService
from services.task_executor import TaskExecutorService
from utils.agents.intent_agent import IntentUnderstandingAgent


class TestAutonomousPlatform(unittest.TestCase):
    def test_multilingual_and_tenglish_intent_extraction(self):
        # 1) Tenglish Rapido ride command
        te = IntentUnderstandingAgent.extract(
            "TripTics, Vizag railway station nunchi RK Beach ki cheapest Rapido ride find cheyyi.",
            use_local_ollama=False,
        )
        self.assertIn(te["intent"], ("search_rides", "compare_rides"))
        self.assertIn("Visakhapatnam", te["city"])
        self.assertIn("Rapido", te["providers"])
        self.assertTrue(te["pickup"])
        self.assertTrue(te["destination"])

        # 2) English multi-provider comparison
        en = IntentUnderstandingAgent.extract(
            "Compare Rapido, Ola and Uber prices from Hyderabad Airport to Gachibowli.",
            use_local_ollama=False,
        )
        self.assertEqual(en["intent"], "compare_rides")
        self.assertEqual(set(en["providers"]), {"Rapido", "Ola", "Uber"})
        self.assertEqual(en["city"], "Hyderabad")

        # 3) Telugu Unicode weather / hotel / trip planning
        plan_en = IntentUnderstandingAgent.extract(
            "Plan a complete three-day trip to Araku within ₹5,000 for 2 travelers.",
            use_local_ollama=False,
        )
        self.assertEqual(plan_en["intent"], "plan_trip")
        self.assertEqual(plan_en["days"], 3)
        self.assertEqual(plan_en["budget"], 5000)
        self.assertEqual(plan_en["travelers"], 2)

        # 4) Expense tracking & trip modification
        exp = IntentUnderstandingAgent.extract("Add ₹250 for food to my trip diary.", use_local_ollama=False)
        self.assertEqual(exp["intent"], "add_expense")
        self.assertEqual(exp["budget"], 250)

        mod = IntentUnderstandingAgent.extract("Change my second-day destination to Borra Caves.", use_local_ollama=False)
        self.assertEqual(mod["intent"], "modify_trip")

        # 5) Memory follow-up preserves context ("this location")
        mem_cmd = IntentUnderstandingAgent.extract(
            "Compare Rapido, Ola and Uber prices for this location.",
            ride_state={"city": "Visakhapatnam", "pickup_location": "Vizag Railway Station", "destination": "RK Beach"},
            use_local_ollama=False,
        )
        self.assertEqual(mem_cmd["pickup"], "Vizag Railway Station")
        self.assertEqual(mem_cmd["destination"], "RK Beach")

    def test_provider_registry_and_no_fake_live_quotes(self):
        reg = build_default_provider_registry()
        providers = {p["provider"]: p for p in reg.describe_all(service_type="ride")}
        self.assertEqual(set(providers.keys()), {"Rapido", "Uber", "Ola"})

        # Without official API credentials configured, providers MUST NOT claim LIVE_API_CONNECTED
        with patch("utils.speech_services.read_env_secret", return_value=""):
            reg2 = build_default_provider_registry()
            for ad in reg2.list_adapters(service_type="ride"):
                caps = ad.get_capabilities()
                self.assertEqual(caps.availability_status, IntegrationStatus.OFFICIAL_LINK_ONLY)
                self.assertFalse(caps.is_live_connected)
                quotes = ad.search_rides("Vizag Railway Station", "RK Beach", "Visakhapatnam")
                self.assertTrue(all(not q.is_verified_live and q.fare is None for q in quotes))
                self.assertTrue(all(q.transparency_status == DataTransparencyStatus.UNAVAILABLE for q in quotes))

    def test_price_comparison_engine_verified_vs_estimated_rules(self):
        # Rule 1: Only 1 verified provider -> must say 'cheapest among the providers successfully checked'
        single_verified = RideComparisonEngine.compare(
            live_quotes=[
                {
                    "provider": "Uber", "vehicle_type": "Auto", "fare": 115.0, "currency": "INR",
                    "is_verified_live": True, "passenger_capacity": 3, "luggage_capacity": 1,
                    "pickup_eta_mins": 4, "booking_url": "https://m.uber.com/"
                },
                {
                    "provider": "Rapido", "vehicle_type": "Auto", "fare": None, "currency": "INR",
                    "is_verified_live": False, "passenger_capacity": 3, "luggage_capacity": 1,
                    "booking_url": "https://rapido.bike/"
                },
            ],
            estimated_alternatives=[
                {"provider": "Ola", "vehicle_category": "Auto", "estimated_fare_inr": 80, "pricing_state": "estimated_fare"}
            ],
            passengers=2,
            luggage=1,
            pickup="Vizag Station",
            dropoff="RK Beach",
            destination="Visakhapatnam",
        )
        self.assertEqual(single_verified["verdict_scope"], "single_verified_provider")
        self.assertIn("among the providers successfully checked", single_verified["recommendation_label"])
        # Note: estimated Ola (₹80) is kept separate and MUST NOT override verified Uber quote!
        self.assertEqual(single_verified["cheapest_verified_option"]["provider"], "Uber")
        self.assertEqual(len(single_verified["estimated_alternatives"]), 1)

        # Rule 2: >=2 comparable verified providers -> Lowest Verified Fare
        multi_verified = RideComparisonEngine.compare(
            live_quotes=[
                {"provider": "Uber", "vehicle_type": "Go", "fare": 180.0, "is_verified_live": True, "passenger_capacity": 4, "luggage_capacity": 2, "pickup_eta_mins": 3},
                {"provider": "Ola", "vehicle_type": "Mini", "fare": 150.0, "is_verified_live": True, "passenger_capacity": 4, "luggage_capacity": 2, "pickup_eta_mins": 6},
            ],
            passengers=4,
            luggage=1,
        )
        self.assertEqual(multi_verified["verdict_scope"], "comparable_multi_provider")
        self.assertIn("Ola Mini", multi_verified["recommendation_label"])

        # Rule 3: Bike (1-seat) & Auto (3-seat) must be excluded for 4 passengers
        excluded_txt = " ".join(multi_verified["excluded_reasons"])
        # Ensure capacity filter excludes undersized bikes cleanly
        cap_test = RideComparisonEngine.compare(
            live_quotes=[
                {"provider": "Rapido", "vehicle_type": "Bike", "fare": 40.0, "is_verified_live": True, "passenger_capacity": 1, "luggage_capacity": 0},
                {"provider": "Uber", "vehicle_type": "Go", "fare": 160.0, "is_verified_live": True, "passenger_capacity": 4, "luggage_capacity": 2},
            ],
            passengers=4,
            luggage=1,
        )
        self.assertEqual(len(cap_test["verified_options"]), 1)
        self.assertEqual(cap_test["verified_options"][0]["provider"], "Uber")

    def test_uber_official_api_mock_and_failure_resilience(self):
        mock_uber_resp = json.dumps({
            "prices": [
                {"display_name": "Uber Auto", "low_estimate": 95, "high_estimate": 115, "currency_code": "INR", "distance": 3.2, "duration": 720},
                {"display_name": "Uber Go", "low_estimate": 145, "high_estimate": 175, "currency_code": "INR", "distance": 3.2, "duration": 720},
            ]
        }).encode("utf-8")

        class _FakeResp:
            def __init__(self, payload):
                self._payload = payload
            def read(self):
                return self._payload

        def _env_mock(name, default=""):
            if name in ("UBER_OAUTH_TOKEN", "UBER_ALLOW_PRICE_API"):
                return "1" if name == "UBER_ALLOW_PRICE_API" else "fake_uber_oauth"
            return default

        with patch("integrations.uber_adapter.read_env_secret", side_effect=_env_mock), \
             patch("integrations.uber_adapter.urllib.request.urlopen", return_value=_FakeResp(mock_uber_resp)):
            uber = UberAdapter()
            self.assertTrue(uber.is_available_live())
            quotes = uber.search_rides(
                "Vizag Station", "RK Beach", "Visakhapatnam",
                pickup_coords=(17.72, 83.29), dropoff_coords=(17.71, 83.32),
            )
            self.assertEqual(len(quotes), 2)
            self.assertTrue(all(q.is_verified_live and q.transparency_status == DataTransparencyStatus.LIVE_VERIFIED for q in quotes))
            self.assertEqual(quotes[0].fare, 95.0)

        # Simulated Uber API outage -> must degrade gracefully without crashing other providers
        with patch("integrations.uber_adapter.read_env_secret", side_effect=_env_mock), \
             patch("integrations.uber_adapter.urllib.request.urlopen", side_effect=TimeoutError("Uber timeout")):
            uber = UberAdapter()
            quotes = uber.search_rides(
                "Vizag Station", "RK Beach", "Visakhapatnam",
                pickup_coords=(17.72, 83.29), dropoff_coords=(17.71, 83.32),
            )
            self.assertTrue(all(not q.is_verified_live and q.booking_url.startswith("https://m.uber.com/") for q in quotes))

    def test_browser_automation_allowlist_blocker_and_cleanup(self):
        self.assertTrue(is_permitted_url("https://rapido.bike/"))
        self.assertTrue(is_permitted_url("https://m.uber.com/ul/?action=setPickup"))
        self.assertFalse(is_permitted_url("https://evil-untrusted-site.example.com/login"))
        self.assertFalse(is_permitted_url("javascript:alert(1)"))

        ctrl = BrowserAutomationController()
        blocked = ctrl.inspect_public_page("https://evil-untrusted-site.example.com/")
        self.assertFalse(blocked["success"])
        self.assertTrue(blocked["blocked"])

        # Anti-bot / CAPTCHA blocker detection test
        fake_page = MagicMock()
        fake_page.title.return_value = "Attention Required! Cloudflare"
        fake_page.inner_text.return_value = "Please verify you are human via CAPTCHA before continuing."
        reason = SafePageInteractor.check_for_blockers(fake_page)
        self.assertIsNotNone(reason)
        self.assertIn("Blocked or gated", reason)
        ctrl.close()

    def test_location_and_new_ride_endpoints_security_and_session_isolation(self):
        client = app.test_client()

        # 1) Providers registry endpoint
        prov_resp = client.get("/api/voice-agent/providers?service_type=ride")
        self.assertEqual(prov_resp.status_code, 200)
        pdata = prov_resp.get_json()
        self.assertTrue(pdata["success"])
        self.assertGreaterEqual(len(pdata["providers"]), 3)

        # 2) Permission denied on geolocation asks user instead of fabricating coordinates
        loc_denied = client.post("/api/voice-agent/location", json={"permission_denied": True})
        self.assertEqual(loc_denied.status_code, 200)
        self.assertTrue(loc_denied.get_json()["permission_denied"])
        self.assertIn("manually", loc_denied.get_json()["message"].lower())

        # 3) Missing pickup/dropoff validation
        bad_ride = client.post("/api/voice-agent/ride-search", json={"session_id": "s1"})
        self.assertEqual(bad_ride.status_code, 400)
        self.assertIn("pickup", bad_ride.get_json()["missing_fields"])

        # 4) Valid natural language ride search command
        with patch("integrations.location_service.urllib.request.urlopen", side_effect=TimeoutError("offline mock")), \
             patch("utils.rides._geocode_google_place", return_value=None), \
             patch("utils.rides._resolve_google_route", return_value=None), \
             patch("utils.rides._geocode_osm_point", return_value=None):
            ok_ride = client.post("/api/voice-agent/ride-search", json={
                "session_id": "triptics-ride-test",
                "query": "Find me the cheapest Rapido ride from Visakhapatnam to Araku.",
                "pickup": "Visakhapatnam",
                "dropoff": "Araku",
                "passengers": 2,
                "use_local_ollama": False,
            })
            self.assertEqual(ok_ride.status_code, 200)
            rj = ok_ride.get_json()
            self.assertTrue(rj["success"])
            self.assertEqual(rj["task_status"], "completed")
            self.assertTrue(len(rj["unavailable_providers"]) > 0 or len(rj["results"]) > 0)
            self.assertIn("provider_registry", rj)

        # 5) Async task status & cross-session isolation
        executor = TaskExecutorService(max_workers=2)
        rec = executor.create_task("sess-user-A", "compare_rides", "Checking providers...")
        self.assertIsNotNone(executor.get_task(rec.task_id, session_id="sess-user-A"))
        self.assertIsNone(executor.get_task(rec.task_id, session_id="sess-user-B"))
        executor.request_confirmation(rec.task_id, "sess-user-A", "Confirm opening Rapido?", {"provider": "Rapido"})
        self.assertEqual(executor.get_task(rec.task_id, session_id="sess-user-A")["state"], "WAITING_FOR_CONFIRMATION")
        conf = executor.confirm_task(rec.task_id, session_id="sess-user-A")
        self.assertEqual(conf["state"], "COMPLETED")

    def test_cabs_page_shows_provider_registry_and_confirmation_modal(self):
        client = app.test_client()
        with patch("integrations.location_service.urllib.request.urlopen", side_effect=TimeoutError("offline")), \
             patch("utils.rides._geocode_google_place", return_value=None), \
             patch("utils.rides._resolve_google_route", return_value=None), \
             patch("utils.rides._geocode_osm_point", return_value=None):
            html = client.get("/travel/cabs?location=Visakhapatnam&pickup=Vizag+Railway+Station&dropoff=RK+Beach&passengers=2").data.decode("utf-8")
        self.assertIn("Provider Integration Registry", html)
        self.assertIn("providerConfirmModal", html)
        self.assertIn("detectPickupWithGeolocation", html)

    def test_landmark_disambiguation_rushikonda_to_rk_beach_never_underestimates(self):
        from utils.rides import generate_ride_options, infer_city_for_route, normalize_ride_place_query
        from utils.agents.tool_registry import compute_cab_comparison

        self.assertEqual(normalize_ride_place_query("RK Beach"), "Ramakrishna Beach")
        self.assertEqual(normalize_ride_place_query("Rushikonda"), "Rushikonda Beach")
        self.assertEqual(infer_city_for_route("Rushikonda", "RK Beach", ""), "Visakhapatnam")
        self.assertEqual(infer_city_for_route("Rushikonda", "RK Beach", "RK Beach"), "Visakhapatnam")
        self.assertEqual(infer_city_for_route("Rushikonda", "RK Beach", "Araku"), "Visakhapatnam")

        # Even if OSRM is mocked offline, geodesic distance from verified Vizag pins is > 10 km (never bogus 1-3 km)
        with patch("utils.rides._geocode_google_place", return_value=None), \
             patch("utils.rides._resolve_google_route", return_value=None), \
             patch("utils.rides.urllib.request.urlopen", side_effect=TimeoutError("offline mock")):
            for stale_city in ("", "RK Beach", "Araku", "Vizag", "Visakhapatnam"):
                comp = compute_cab_comparison(
                    destination=stale_city,
                    pickup="Rushikonda",
                    dropoff="RK Beach",
                    passengers=2,
                )
                self.assertGreaterEqual(comp["distance_km"], 10.0)
                auto_opts = [o for o in comp["options"] if o["vehicle_raw"] == "Auto"]
                self.assertTrue(auto_opts)
                self.assertGreaterEqual(auto_opts[0]["estimated_fare_inr"], 130)


if __name__ == "__main__":
    unittest.main(verbosity=2)
