import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as triptics_app
from utils import trip_tracker
from utils.budget_engine import calculate_comprehensive_budget
from utils.rides import generate_ride_options
from utils.transport_fares import calculate_mode_fare, load_city_transport_db, resolve_city_tariff_profile


class TestLocalTransportPricingAndItineraryUI(unittest.TestCase):
    """Comprehensive suite covering Part 1-8 transport pricing, budget integration & zigzag itinerary UI."""

    def test_tariff_database_schema_completeness(self):
        db = load_city_transport_db()
        cities = db.get("cities") or {}
        for req_city in ("visakhapatnam", "vijayawada", "hyderabad", "bengaluru", "goa", "india_hill_rural", "india_default"):
            self.assertIn(req_city, cities)
            c = cities[req_city]
            self.assertTrue(c.get("city"))
            self.assertTrue(c.get("source"))
            self.assertTrue(c.get("last_updated"))
            self.assertGreater(len(c.get("categories") or []), 3)
            for item in c["categories"]:
                for field in ("transport_name", "category", "minimum_fare", "per_km_fare", "additional_charges", "source", "last_updated"):
                    self.assertIn(field, item)

    def test_city_specific_rates_differ_honestly(self):
        """Visakhapatnam, Vijayawada, Hyderabad, and Bengaluru must produce distinct city fares & sources."""
        city_autos = {}
        for city in ("Visakhapatnam", "Vijayawada", "Hyderabad", "Bengaluru"):
            res = generate_ride_options(city, pickup="City Center", dropoff="Museum", distance_km=10.0)
            self.assertTrue(res["is_exact_city_tariff"])
            self.assertIn(city.lower(), res["tariff_city"].lower())
            local_auto = next((r for r in res["rides"] if r["provider"] == "Local Auto"), None)
            self.assertIsNotNone(local_auto, f"Missing Local Auto for {city}")
            self.assertFalse(local_auto["is_live"])
            self.assertEqual(local_auto["pricing_state"], "estimated_fare")
            self.assertTrue(local_auto["price_source"])
            city_autos[city] = local_auto

        # Compare rates: Bengaluru (₹15/km, base 30) & Hyderabad (₹14/km) vs Vijayawada (₹12/km, base 25)
        self.assertGreater(city_autos["Bengaluru"]["estimated_total_cost"], city_autos["Vijayawada"]["estimated_total_cost"])
        self.assertGreater(city_autos["Hyderabad"]["estimated_total_cost"], city_autos["Vijayawada"]["estimated_total_cost"])
        self.assertNotEqual(city_autos["Visakhapatnam"]["price_source"], city_autos["Bengaluru"]["price_source"])

    def test_distance_scaling_minimum_floor_waiting_and_night_surcharge(self):
        profile, is_exact = resolve_city_tariff_profile("Bengaluru", "india")
        self.assertTrue(is_exact)
        auto = next(c for c in profile["categories"] if c["category"] == "Local Auto")

        # Minimum fare floor on tiny distance (0.5 km <= 2.0 km base -> ₹30)
        tiny = calculate_mode_fare(auto, 0.5, 5, time_of_day="day", has_verified_distance=True)
        self.assertEqual(tiny["fare_breakdown"]["distance_charge"], 0)
        self.assertGreaterEqual(tiny["estimated_min_fare"], 28)

        # Longer trip > shorter trip
        short_trip = calculate_mode_fare(auto, 3.0, 10, time_of_day="day", has_verified_distance=True)
        long_trip = calculate_mode_fare(auto, 14.0, 35, time_of_day="day", has_verified_distance=True)
        self.assertGreater(long_trip["estimated_total_cost"], short_trip["estimated_total_cost"])

        # Heavy congestion waiting charge > smooth traffic
        smooth = calculate_mode_fare(auto, 10.0, 18, time_of_day="day", has_verified_distance=True)
        jammed = calculate_mode_fare(auto, 10.0, 52, time_of_day="day", has_verified_distance=True)
        self.assertGreater(jammed["fare_breakdown"]["waiting_charge"], smooth["fare_breakdown"]["waiting_charge"])
        self.assertGreater(jammed["estimated_total_cost"], smooth["estimated_total_cost"])

        # Night surcharge (+50%)
        night = calculate_mode_fare(auto, 10.0, 24, time_of_day="night", has_verified_distance=True)
        self.assertTrue(night["night_surcharge_applied"])
        self.assertGreater(night["fare_breakdown"]["night_surcharge"], 0)
        self.assertGreater(night["estimated_total_cost"], smooth["estimated_total_cost"])

    def test_category_coverage_and_relevance_filtering(self):
        # Standard street route in Visakhapatnam -> includes Bus, Bike Taxi, Local Auto, Local Taxi, Uber, Ola, Rapido, Rental Car, excludes Airport/Rail counter
        std = generate_ride_options("Visakhapatnam", pickup="RK Beach", dropoff="Kailasagiri", distance_km=8.0)
        cats = {r["category"] for r in std["rides"]}
        provs = {r["provider"] for r in std["rides"]}
        for expected_cat in ("Local Bus", "Bike Taxi", "Local Auto", "Local Taxi", "Rental Car", "Cab"):
            self.assertIn(expected_cat, cats)
        for app_prov in ("Uber", "Ola", "Rapido"):
            self.assertIn(app_prov, provs)
        self.assertNotIn("Airport Cab", cats)
        self.assertNotIn("Railway Station Transport", cats)

        # Airport route -> Airport Cab appears
        air = generate_ride_options("Hyderabad", pickup="RGIA Airport", dropoff="Charminar", distance_km=24.0)
        self.assertIn("Airport Cab", {r["category"] for r in air["rides"]})

        # Railway route -> Railway Station Transport appears
        rail = generate_ride_options("Vijayawada", pickup="Vijayawada Junction Railway Station", dropoff="Benz Circle", distance_km=5.5)
        self.assertIn("Railway Station Transport", {r["category"] for r in rail["rides"]})

        # Goa -> No Uber/Ola/Rapido
        goa = generate_ride_options("Goa", pickup="Madgaon", dropoff="Panaji", distance_km=32.0)
        self.assertFalse(any(r["provider"] in ("Uber", "Ola", "Rapido") for r in goa["rides"]))

    def test_missing_distance_and_unlisted_city_disclosure(self):
        with patch("utils.rides._OSRM_ROUTE_CACHE", {}), \
             patch("utils.rides._OSM_GEOCODE_CACHE", {}), \
             patch("utils.rides._geocode_google_place", return_value=None), \
             patch("utils.rides._resolve_google_route", return_value=None), \
             patch("utils.rides.urllib.request.urlopen", side_effect=TimeoutError("offline")):
            unavail = generate_ride_options("Visakhapatnam", pickup="Current Location", dropoff="")
        self.assertFalse(unavail["distance_verified"])
        for r in unavail["rides"]:
            self.assertEqual(r["pricing_state"], "price_unavailable")
            self.assertIsNone(r["estimated_total_cost"])
            self.assertIsNone(r["estimated_min_fare"])
            self.assertIsNone(r["estimated_max_fare"])

        # Unlisted town discloses fallback benchmark
        other = generate_ride_options("Hubli", pickup="Hubli Station", dropoff="Unkal Lake", distance_km=6.0)
        self.assertFalse(other["is_exact_city_tariff"])
        self.assertIn("unavailable", other["rides"][0]["price_source"].lower())

    def test_budget_integration_estimate_vs_actual_expense(self):
        # 1. Budget engine accepts selected local transport cost without double-counting
        rep = calculate_comprehensive_budget(
            days=3,
            travelers=2,
            user_budget=25000,
            selected_local_transport_cost=1800,
        )
        loc_row = next(b for b in rep["breakdown"] if "Local City Transport" in b["category"])
        self.assertEqual(loc_row["amount"], 1800)

        # 2. Trip diary keeps indicative estimate separate from actual paid expenses
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
            tmp_path = tf.name
        try:
            with patch.object(trip_tracker, "DATA_FILE", tmp_path):
                tid = trip_tracker.create_or_update_trip("Visakhapatnam", "2026-12-01", "2026-12-04", origin="Hyderabad", travelers=2, budget=15000)
                client = triptics_app.app.test_client()
                res_est = client.post("/api/trip-diary/estimate-transport", json={
                    "trip_id": tid,
                    "transport_name": "Local Auto-Rickshaw",
                    "estimated_total_cost": 180,
                    "estimated_min_fare": 165,
                    "estimated_max_fare": 225,
                    "pickup": "Visakhapatnam Railway Station",
                    "dropoff": "RK Beach",
                    "distance_km": 11.2,
                    "price_source": "AP RTA Benchmark",
                })
                self.assertEqual(res_est.status_code, 200)
                d_est = res_est.get_json()
                self.assertFalse(d_est["recorded_as_actual_payment"])
                self.assertEqual(d_est["estimated_transport_total"], 180.0)
                self.assertEqual(d_est["transport_total"], 0.0)
                self.assertEqual(d_est["grand_total"], 0.0)

                # Now log actual paid ride expense -> updates all 4 budget metrics
                res_act = client.post("/trip-diary/add-expense", json={
                    "trip_id": tid,
                    "title": "Auto RK Beach Ride",
                    "amount": 175,
                    "category": "transport",
                    "payment_mode": "PhonePe UPI",
                })
                self.assertEqual(res_act.status_code, 200)
                d_act = res_act.get_json()
                self.assertEqual(d_act["transport_total"], 175.0)
                self.assertEqual(d_act["grand_total"], 175.0)
                self.assertEqual(d_act["remaining_balance"], 14825.0)
                self.assertEqual(d_act["per_person_share"], 87.5)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_results_zigzag_itinerary_typography_and_cabs_ui(self):
        client = triptics_app.app.test_client()
        coords = {"ramakrishna beach": (17.7113, 83.3183), "rk beach": (17.7113, 83.3183), "kailasagiri": (17.7492, 83.3422)}
        # Cabs page renders city tariff details, breakdown & night window selector (isolated cache)
        with patch("utils.rides._OSRM_ROUTE_CACHE", {}), \
             patch("utils.rides._OSM_GEOCODE_CACHE", {}), \
             patch("utils.rides._geocode_google_place", return_value=None), \
             patch("utils.rides._resolve_google_route", return_value=None), \
             patch("utils.rides.urllib.request.urlopen", side_effect=TimeoutError("offline")), \
             patch("utils.rides._geocode_osm_point", side_effect=lambda q, **kw: coords.get(str(q).split(",")[0].strip().lower())), \
             patch("services.live_ride_service._try_gemini_google_search_fare_benchmark", return_value=None):
            cabs_html = client.get("/travel/cabs?location=Visakhapatnam&pickup=RK+Beach&dropoff=Kailasagiri&time_of_day=night").data.decode("utf-8")
        self.assertIn("Tariff Profile:", cabs_html)
        self.assertIn("Night Meter Window Active", cabs_html)
        self.assertIn("View Fare Breakdown", cabs_html)

        # Planner results for 4 days -> verifies Day 1/3 Left vs Day 2/4 Right zigzag & typography classes
        ui_diary_path = os.path.join(tempfile.gettempdir(), "triptics_ui_test_diary.json")
        try:
            with patch("utils.trip_tracker.DATA_FILE", ui_diary_path):
                res = client.post("/planner", data={
                    "starting_city": "Hyderabad",
                    "target_state": "Visakhapatnam",
                    "days": "4",
                    "travelers": "2",
                    "budget": "25000",
                    "trip_type": "all",
                })
        finally:
            if os.path.exists(ui_diary_path):
                os.remove(ui_diary_path)
        self.assertEqual(res.status_code, 200)
        html = res.data.decode("utf-8")
        self.assertIn('id="itineraryLeftCol"', html)
        self.assertIn('id="itineraryRightCol"', html)
        self.assertIn('id="itineraryMobileCol"', html)
        self.assertIn("DAY 1", html)
        self.assertIn("DAY 2", html)
        self.assertIn("DAY 3", html)
        self.assertIn("DAY 4", html)
        self.assertIn("tt-dest-title", html)
        self.assertIn("Smart Stays", html)
        self.assertIn("radisson blu resort rushikonda", html.lower())
        self.assertNotIn("Budget Guardian Breakdown", html)
        self.assertNotIn("Low-Cost Cab Comparison", html)
        self.assertNotIn("{ {", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
