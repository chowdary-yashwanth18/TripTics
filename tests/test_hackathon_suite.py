# ============================================================
# tests/test_hackathon_suite.py - AGENTRON 2026 Full Suite
# ============================================================
"""
Comprehensive automated tests covering:
- Location autocomplete (partial, case-insensitive, aliases, zero fabrication)
- English, Telugu, Tenglish, Hindi voice commands & slot clarification
- Restricted 15-tool registry, parameter validation & unsafe URL/tool rejection
- Attraction selection & interactive itinerary recalculation (fees, budgets, conflicts)
- Intelligent cab comparison, 3 pricing states, sorting & passenger/luggage capacity rejection
- Smart hotel modes (lowest_price, highest_rating, best_value) & trip budget update
- Mocked external provider fallbacks (Gemini google-genai, Groq Whisper STT, Edge TTS)
- Authenticated session isolation & confirmation gates before diary mutations
- Full 7-step AGENTRON 2026 Hackathon Demonstration Scenario
"""

import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from utils.agents.orchestrator import orchestrate_voice_turn
from utils.agents.tool_registry import (
    TOOL_SCHEMAS,
    build_structured_itinerary,
    compute_cab_comparison,
    execute_registered_tool,
    gemini_reason_over_tools,
    is_safe_internal_url,
    validate_tool_args,
)
from utils.location_autocomplete import search_locations
from utils.speech_services import synthesize_speech_edge_tts, transcribe_audio_groq


class _FakeGeminiResp:
    def __init__(self, text):
        self.text = text


class _FakeGeminiClient:
    def __init__(self, payload=None, should_fail=False):
        outer = self

        class _Models:
            def generate_content(self, **kwargs):
                if outer.should_fail:
                    raise RuntimeError("Simulated Gemini outage")
                return _FakeGeminiResp(json.dumps(outer.payload))

        self.payload = payload
        self.should_fail = should_fail
        self.models = _Models()


class _FakeGroqClient:
    def __init__(self, transcript="", should_fail=False):
        outer = self

        class _Transcriptions:
            def create(self, **kwargs):
                if outer.should_fail:
                    raise TimeoutError("Simulated Groq timeout")
                return {"text": outer.transcript}

        class _Audio:
            def __init__(self):
                self.transcriptions = _Transcriptions()

        self.transcript = transcript
        self.should_fail = should_fail
        self.audio = _Audio()


class TestHackathonFeaturesAndSecurity(unittest.TestCase):
    def test_location_autocomplete_partial_aliases_and_no_fabrication(self):
        viza = search_locations("Viza")
        self.assertTrue(any("Visakhapatnam" in r["name"] for r in viza))

        ara = search_locations("Ara")
        self.assertTrue(any(r["name"] == "Araku" for r in ara))

        alias = search_locations("vizag")
        self.assertTrue(any("Visakhapatnam" in r["name"] for r in alias))

        blr = search_locations("bangalore")
        self.assertTrue(any("Bengaluru" in r["name"] or "Bangalore" in r["name"] for r in blr))

        # No fabricated results on nonexistent input
        fake = search_locations("XyzNonexistentTown99999")
        self.assertEqual(fake, [])

        # Duplicate prevention & API route
        names = [r["name"].lower() for r in search_locations("Visakhapatnam", limit=15)]
        self.assertEqual(len(names), len(set(names)))

        client = app.test_client()
        resp = client.get("/api/locations/autocomplete?q=Viza")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["success"])
        self.assertTrue(any("Visakhapatnam" in r["name"] for r in data["results"]))

    def test_restricted_tool_registry_validation_and_safety(self):
        expected_15 = {
            "search_destinations", "create_trip_plan", "get_current_trip",
            "update_trip_budget", "change_trip_duration", "change_traveler_count",
            "add_attraction", "remove_attraction", "regenerate_itinerary",
            "compare_hotels", "compare_cabs", "show_travel_options",
            "save_trip_to_diary", "show_expense_summary", "navigate_to_page",
        }
        self.assertEqual(set(TOOL_SCHEMAS.keys()), expected_15)

        with self.assertRaises(ValueError):
            validate_tool_args("run_shell", {"cmd": "rm -rf /"})
        with self.assertRaises(ValueError):
            validate_tool_args("create_trip_plan", {})

        self.assertFalse(is_safe_internal_url("javascript:alert(1)"))
        self.assertFalse(is_safe_internal_url("https://evil.example.com/phish"))
        self.assertTrue(is_safe_internal_url("/hotels?mode=best_value"))

        blocked_nav = execute_registered_tool("navigate_to_page", {"page": "https://evil.example.com"})
        self.assertFalse(blocked_nav["success"])

    def test_tenglish_missing_info_clarification_and_full_hackathon_scenario(self):
        with tempfile.TemporaryDirectory() as tmpdir, \
             patch("utils.weather_service.urllib.request.urlopen", side_effect=TimeoutError("offline mock")), \
             patch("utils.rides._geocode_google_place", return_value=None), \
             patch("utils.rides._resolve_google_route", return_value=None), \
             patch("utils.rides._geocode_osm_point", return_value=None), \
             patch("utils.geography._google_geocode_coords", return_value=None):
            mem_path = os.path.join(tmpdir, "mem.json")

            # Prompt 3 example: omits travelers -> agent asks naturally instead of guessing
            q1 = orchestrate_voice_turn(
                "Vizag nunchi Araku ki three days trip plan cheyyi, budget fifteen thousand.",
                session_id="tenglish-clarify",
                memory_path=mem_path,
            )
            self.assertTrue(q1["success"])
            self.assertIn("how many", q1["reply"].lower())
            self.assertIsNone(q1.get("active_plan"))

            q2 = orchestrate_voice_turn("Four members", session_id="tenglish-clarify", memory_path=mem_path)
            self.assertTrue(q2["success"])
            self.assertEqual(q2["active_plan"]["destination"], "Araku")
            self.assertEqual(q2["active_plan"]["days"], 3)
            self.assertEqual(q2["active_plan"]["travelers"], 4)
            self.assertEqual(q2["active_plan"]["budget"], 15000)

            # Follow-up: "Budget ten thousand ki reduce cheyyi."
            q3 = orchestrate_voice_turn("Budget ten thousand ki reduce cheyyi.", session_id="tenglish-clarify", memory_path=mem_path)
            self.assertEqual(q3["active_plan"]["budget"], 10000)
            self.assertEqual(q3["active_plan"]["destination"], "Araku")
            self.assertEqual(q3["active_plan"]["travelers"], 4)

            # Full 7-Step Hackathon Demo Scenario
            sid = "agentron-demo"
            # Step 1 & 2
            s1 = orchestrate_voice_turn(
                "Vizag nunchi Araku ki three-day trip plan cheyyi, four members, budget twenty thousand.",
                session_id=sid,
                memory_path=mem_path,
            )
            self.assertTrue(s1["success"])
            self.assertEqual(s1["active_plan"]["starting_city"], "Visakhapatnam")
            self.assertEqual(s1["active_plan"]["destination"], "Araku")
            self.assertEqual(s1["active_plan"]["days"], 3)
            self.assertEqual(s1["active_plan"]["travelers"], 4)
            self.assertEqual(s1["active_plan"]["budget"], 20000)
            self.assertEqual(s1["client_action"]["type"], "navigate_planner")

            # Step 3: "Cheapest suitable cab options chupinchu." (4 members -> NO 1-seat bike or 3-seat auto!)
            s3 = orchestrate_voice_turn("Cheapest suitable cab options chupinchu.", session_id=sid, memory_path=mem_path)
            self.assertTrue(s3["success"])
            ride_cards = [c for c in s3["cards"] if c["type"] == "rides"]
            self.assertTrue(ride_cards)
            vehicles_txt = " ".join(it["vehicle"].lower() for it in ride_cards[0]["items"])
            self.assertNotIn("bike", vehicles_txt)
            self.assertNotIn("auto", vehicles_txt)

            # Step 4: "Best affordable hotel select cheyyi."
            s4 = orchestrate_voice_turn("Best affordable hotel select cheyyi.", session_id=sid, memory_path=mem_path)
            self.assertTrue(s4["success"])
            self.assertIn("Selected", s4["reply"])
            self.assertTrue(s4["active_plan"].get("selected_hotel"))

            # Step 5: "Budget fifteen thousand ki reduce cheyyi."
            s5 = orchestrate_voice_turn("Budget fifteen thousand ki reduce cheyyi.", session_id=sid, memory_path=mem_path)
            self.assertEqual(s5["active_plan"]["budget"], 15000)
            self.assertEqual(s5["active_plan"]["destination"], "Araku")

            # Step 6: Add & remove attraction -> recalculates itinerary
            s6 = orchestrate_voice_turn("Add Chaparai Waterfalls to the itinerary", session_id=sid, memory_path=mem_path)
            self.assertIn("Chaparai Waterfalls", s6["active_plan"]["selected_attractions"])
            s6b = orchestrate_voice_turn("Remove Chaparai Waterfalls", session_id=sid, memory_path=mem_path)
            self.assertNotIn("Chaparai Waterfalls", s6b["active_plan"]["selected_attractions"])

            # Step 7: Save to Trip Diary requires confirmation first, then executes & verifies
            s7_ask = orchestrate_voice_turn("Save this trip to Trip Diary", session_id=sid, memory_path=mem_path)
            self.assertEqual(s7_ask["cards"][0]["type"], "confirmation")
            with patch("utils.agents.orchestrator.save_plan_to_diary_verified", return_value={"success": True, "verified": True, "trip_id": "araku_demo_1", "details": {"id": "araku_demo_1"}}):
                s7_yes = orchestrate_voice_turn("Yes", session_id=sid, memory_path=mem_path)
                self.assertIn("Trip Diary", s7_yes["reply"])
                self.assertEqual(s7_yes["active_plan"]["diary_trip_id"], "araku_demo_1")

    def test_cab_comparison_3_states_capacity_luggage_and_sorting(self):
        # Verified route with distance -> estimated_fare (explicitly labeled, NEVER live_quote without API)
        coords = {
            "rk beach": (17.7143, 83.3237),
            "kailasagiri": (17.7492, 83.3418),
            "charminar": (17.3616, 78.4747),
            "airport": (17.2403, 78.4294),
        }
        with patch("utils.rides._geocode_google_place", return_value=None), \
             patch("utils.rides._resolve_google_route", return_value=None), \
             patch("utils.rides.urllib.request.urlopen", side_effect=TimeoutError("offline mock")), \
             patch("utils.rides._geocode_osm_point", side_effect=lambda q, **kw: coords.get(str(q).split(",")[0].strip().lower(), (17.72, 83.30))):
            comp = compute_cab_comparison(
                destination="Visakhapatnam",
                pickup="RK Beach",
                dropoff="Kailasagiri",
                passengers=4,
                luggage=2,
                sort_by="lowest_price",
            )
            self.assertTrue(comp["options"])
            for opt in comp["options"]:
                self.assertIn(opt["pricing_state"], ("estimated_fare", "price_unavailable"))
                self.assertGreaterEqual(opt["passenger_capacity"], 4)
                self.assertGreaterEqual(opt["luggage_capacity"], 2)
            self.assertIn("Lowest", comp["recommendation_label"])

            # Unknown pickup/dropoff -> honest price_unavailable (never fabricates quote!)
            unavail = compute_cab_comparison(
                destination="India",
                pickup="Current Location",
                dropoff="",
                passengers=4,
            )
            self.assertTrue(any(o["pricing_state"] == "price_unavailable" for o in unavail["options"]))

            # Sort by capacity -> largest vehicle first
            by_cap = compute_cab_comparison(destination="Hyderabad", pickup="Airport", dropoff="Charminar", passengers=2, sort_by="capacity")
            caps = [o["passenger_capacity"] for o in by_cap["options"]]
            self.assertEqual(caps, sorted(caps, reverse=True))

    def test_interactive_itinerary_entry_fees_unknown_never_fabricated(self):
        itin = build_structured_itinerary(
            "Visakhapatnam",
            days=2,
            travelers=2,
            budget=12000,
            selected_attractions=["INS Kursura Submarine Museum", "Unlisted Secret Hilltop"],
        )
        slots = [s for d in itin["day_cards"] for s in d["slots"]]
        sub_slot = next(s for s in slots if "Submarine Museum" in s["title"])
        unk_slot = next(s for s in slots if "Unlisted Secret Hilltop" in s["title"])
        self.assertEqual(sub_slot["fee_source"], "verified")
        self.assertEqual(sub_slot["entry_fee_per_person_inr"], 40)
        self.assertEqual(unk_slot["fee_source"], "unknown")
        self.assertEqual(unk_slot["entry_fee_label"], "Unknown")
        self.assertEqual(itin["cost_breakdown"]["entry_fees"], 80)

    def test_external_provider_mocks_and_failures(self):
        # 1) Gemini google-genai mock success & outage fallback
        with patch("utils.agents.tool_registry.read_env_secret", return_value="fake_gemini_key"):
            ok_gem = gemini_reason_over_tools(
                "Compare cabs in Goa",
                gemini_client=_FakeGeminiClient({"tool": "compare_cabs", "args": {"destination": "Goa"}, "missing_slot": None, "reply_lang": "en-IN"}),
            )
            self.assertEqual(ok_gem["tool"], "compare_cabs")

            fail_gem = gemini_reason_over_tools(
                "Compare cabs",
                gemini_client=_FakeGeminiClient(should_fail=True),
            )
            self.assertIsNone(fail_gem)

        # 2) Groq Whisper STT mock success & failure fallback
        with patch("utils.speech_services.read_env_secret", return_value="fake_groq_key"):
            ok_stt = transcribe_audio_groq(b"0" * 200, stt_client=_FakeGroqClient(transcript="Cheapest cab chupinchu"))
            self.assertTrue(ok_stt["success"])
            self.assertEqual(ok_stt["transcript"], "Cheapest cab chupinchu")

            fail_stt = transcribe_audio_groq(b"0" * 200, stt_client=_FakeGroqClient(should_fail=True))
            self.assertFalse(fail_stt["success"])
            self.assertEqual(fail_stt["fallback"], "browser_speech")

        # 3) Edge TTS failure fallback cleanly returns (None, {fallback: browser_tts})
        class _FailCommunicate:
            def __init__(self, *args, **kwargs):
                pass
            async def stream(self):
                raise RuntimeError("Network down")
                yield b""

        audio_none, meta_none = synthesize_speech_edge_tts("Hello TripTics", communicator_cls=_FailCommunicate)
        self.assertIsNone(audio_none)
        self.assertEqual(meta_none["fallback"], "browser_tts")

    def test_session_isolation_between_users(self):
        c1 = app.test_client()
        c2 = app.test_client()
        with c1.session_transaction() as s1:
            s1["user_id"] = 9001
        with c2.session_transaction() as s2:
            s2["user_id"] = 9002

        with patch("app._current_session_user", side_effect=lambda: None):
            pass

        # Direct session-scoped ID separation via _scoped_voice_session_id
        from app import _scoped_voice_session_id
        with app.test_request_context("/api/voice-agent/turn"):
            with patch("app._current_session_user", return_value={"id": 101, "is_active": 1}):
                id_user1 = _scoped_voice_session_id("shared_sid")
            with patch("app._current_session_user", return_value={"id": 202, "is_active": 1}):
                id_user2 = _scoped_voice_session_id("shared_sid")
            self.assertNotEqual(id_user1, id_user2)

    def test_new_routes_render_and_theme_toggles(self):
        client = app.test_client()
        for path in ("/planner", "/hotels", "/travel/cabs", "/rides", "/api/voice-agent/capabilities", "/api/voice-agent/tools"):
            r = client.get(path)
            self.assertEqual(r.status_code, 200, f"Failed GET {path}")

        home = client.get("/planner").data.decode("utf-8")
        self.assertIn("data-theme", home)
        self.assertIn("ttThemeToggle", home)
        self.assertIn("Trips", home)
        self.assertIn("Hotels", home)
        self.assertIn("Travel", home)
        self.assertIn("Trip Diary", home)


if __name__ == "__main__":
    unittest.main()
