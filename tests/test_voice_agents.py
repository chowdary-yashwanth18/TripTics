# ============================================================
# tests/test_voice_agents.py  -  TripTics 2.0 Voice Agent Suite
# ============================================================
"""Staged tests for TripTics 2.0 memory, agents, orchestrator, and routes."""

import os
import tempfile
import unittest

from utils.agents import (
    AccommodationResearchAgent,
    AgentResult,
    BudgetGuardianAgent,
    DestinationDiscoveryAgent,
    EmergencyReplanningAgent,
    GroupCoordinationAgent,
    TravelPlanningAgent,
    normalize_lang,
    orchestrate_voice_turn,
    parse_voice_intent,
    strip_markdown_for_speech,
)
from utils.travel_memory import (
    append_turn,
    get_active_plan,
    list_saved_plans,
    load_memory,
    reset_session,
    resume_saved_plan,
    save_active_plan,
    update_preferences,
)


class TestStage1MemoryAndBase(unittest.TestCase):
    """Stage 1: Persistent travel memory and shared agent contracts."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.mem_path = os.path.join(self.tmp_dir.name, "agent_memory.json")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_language_normalization_en_te_hi(self):
        self.assertEqual(normalize_lang("te"), "te-IN")
        self.assertEqual(normalize_lang("Telugu"), "te-IN")
        self.assertEqual(normalize_lang("hi-IN"), "hi-IN")
        self.assertEqual(normalize_lang("hindi"), "hi-IN")
        self.assertEqual(normalize_lang("unknown"), "en-IN")

    def test_speech_markdown_cleanup_keeps_telugu_hindi_text(self):
        raw = "### 🌿 **Trip Plan**: Spend ₹15,000 in `Araku`!\n* Visit Borra Caves"
        spoken = strip_markdown_for_speech(raw)
        self.assertNotIn("**", spoken)
        self.assertNotIn("###", spoken)
        self.assertIn("rupees 15,000", spoken)
        self.assertIn("Araku", spoken)

        te_raw = "**అరకు ట్రిప్** బడ్జెట్ ₹15,000 మాత్రమే."
        self.assertIn("అరకు ట్రిప్", strip_markdown_for_speech(te_raw))

    def test_persistent_memory_preferences_plan_and_resume(self):
        prefs = update_preferences(
            {"home_city": "Visakhapatnam", "preferred_language": "te-IN", "travel_style": "nature"},
            session_id="demo",
            memory_path=self.mem_path,
        )
        self.assertEqual(prefs["home_city"], "Visakhapatnam")
        self.assertEqual(prefs["preferred_language"], "te-IN")

        p1 = save_active_plan(
            {"destination": "Araku", "starting_city": "Visakhapatnam", "days": 5, "budget": 20000, "travelers": 2},
            session_id="demo",
            memory_path=self.mem_path,
        )
        self.assertEqual(get_active_plan("demo", memory_path=self.mem_path)["budget"], 20000)

        # Save a second plan while archiving the first unfinished draft
        save_active_plan(
            {"destination": "Munnar", "starting_city": "Hyderabad", "days": 4, "budget": 25000, "travelers": 2},
            archive_existing=True,
            session_id="demo",
            memory_path=self.mem_path,
        )
        saved = list_saved_plans("demo", memory_path=self.mem_path)
        self.assertEqual(len(saved), 2)

        resumed = resume_saved_plan(p1["plan_id"], session_id="demo", memory_path=self.mem_path)
        self.assertEqual(resumed["destination"], "Araku")

        append_turn("user", "Reduce budget to 15000", lang="en-IN", session_id="demo", memory_path=self.mem_path)
        mem = load_memory("demo", memory_path=self.mem_path)
        self.assertEqual(len(mem["history"]), 1)

        reset_session("demo", keep_preferences=True, memory_path=self.mem_path)
        after = load_memory("demo", memory_path=self.mem_path)
        self.assertIsNone(after["active_plan"])
        self.assertEqual(after["preferences"]["home_city"], "Visakhapatnam")
        self.assertEqual(len(after["saved_plans"]), 2)

    def test_agent_result_contract(self):
        res = AgentResult(agent_name="PlannerAgent", success=True, summary="**Done** ₹5,000").to_dict()
        self.assertEqual(res["agent_name"], "PlannerAgent")
        self.assertIn("rupees 5,000", res["speech_summary"])


class TestStage2SpecialisedAgents(unittest.TestCase):
    """Stage 2: Verify all 6 specialised agents call existing TripTics functions safely."""

    def test_planner_and_budget_guardian_agents(self):
        ctx = {
            "starting_city": "Visakhapatnam",
            "destination": "Araku",
            "days": 3,
            "travelers": 2,
            "budget": 20000,
        }
        plan_res = TravelPlanningAgent().safe_run(ctx)
        self.assertTrue(plan_res.success)
        self.assertEqual(plan_res.data["chosen_destination"], "Araku")
        self.assertTrue(plan_res.data["itinerary"])

        ctx["top_pick"] = plan_res.data["top_pick"]
        ctx["budget"] = 1500
        budget_res = BudgetGuardianAgent().safe_run(ctx)
        self.assertTrue(budget_res.success)
        self.assertTrue(budget_res.data["is_over_budget"])
        self.assertGreater(budget_res.data["estimated_total"], 1500)

    def test_discovery_accommodation_emergency_and_group_agents(self):
        disc = DestinationDiscoveryAgent().safe_run(
            {"starting_city": "Hyderabad", "destination": "all", "days": 3, "travelers": 2, "budget": 20000}
        )
        self.assertTrue(disc.success)
        self.assertTrue(disc.data["options"])

        stays = AccommodationResearchAgent().safe_run(
            {"destination": "Araku", "days": 3, "travelers": 3, "budget": 18000}
        )
        self.assertTrue(stays.success)
        self.assertEqual(stays.data["rooms_needed"], 2)
        self.assertTrue(stays.data["recommended_stays"])

        emerg = EmergencyReplanningAgent().safe_run(
            {"destination": "Visakhapatnam", "message": "It is raining, suggest indoor backup"}
        )
        self.assertTrue(emerg.success)
        self.assertTrue(emerg.data["disruption_detected"])
        self.assertIn("weather", emerg.data)

        grp = GroupCoordinationAgent().safe_run(
            {"destination": "Araku", "travelers": 5, "days": 3, "budget": 15000, "sync_to_diary": False}
        )
        self.assertTrue(grp.success)
        self.assertEqual(grp.data["rooms"], 3)
        self.assertEqual(grp.data["per_person_cost"], 3000.0)


class TestStage3OrchestratorAndRoutes(unittest.TestCase):
    """Stage 3: Multilingual Agentic Orchestrator + Flask API endpoints."""

    def test_multi_turn_plan_and_budget_reduction(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            res1 = orchestrate_voice_turn(
                "Plan a five-day trip within ₹20,000",
                language="en-IN",
                session_id="stage3-plan",
                memory_path=mem_path,
            )
            self.assertTrue(res1["success"])
            self.assertEqual(res1["language"], "en-IN")
            self.assertTrue(res1["speech_text"])
            self.assertIn("TravelPlanningAgent", res1["agents_used"])
            self.assertIn("BudgetGuardianAgent", res1["agents_used"])
            self.assertEqual(res1["active_plan"]["days"], 5)
            self.assertEqual(res1["active_plan"]["budget"], 20000)

            res2 = orchestrate_voice_turn(
                "Reduce the budget to ₹15,000",
                language="en-IN",
                session_id="stage3-plan",
                memory_path=mem_path,
            )
            self.assertTrue(res2["success"])
            self.assertEqual(res2["active_plan"]["days"], 5)
            self.assertEqual(res2["active_plan"]["budget"], 15000)
            self.assertIn("BudgetGuardianAgent", res2["agents_used"])
            self.assertIn("AccommodationResearchAgent", res2["agents_used"])
            self.assertTrue(res2["tasks"])

    def test_telugu_and_hindi_orchestration(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            te_res = orchestrate_voice_turn(
                "అరకు 3 రోజులు 15000 బడ్జెట్ ట్రిప్ ప్లాన్",
                language="te-IN",
                session_id="stage3-te",
                memory_path=mem_path,
            )
            self.assertTrue(te_res["success"])
            self.assertEqual(te_res["language"], "te-IN")
            self.assertEqual(te_res["active_plan"]["days"], 3)
            self.assertEqual(te_res["active_plan"]["budget"], 15000)
            self.assertIn("తెలుగు", te_res["reply"])

            hi_res = orchestrate_voice_turn(
                "जयपुर 4 दिन 18000 बजट होटल",
                language="hi-IN",
                session_id="stage3-hi",
                memory_path=mem_path,
            )
            self.assertTrue(hi_res["success"])
            self.assertEqual(hi_res["language"], "hi-IN")
            self.assertEqual(hi_res["active_plan"]["days"], 4)
            self.assertEqual(hi_res["active_plan"]["budget"], 18000)
            self.assertIn("हिन्दी", hi_res["reply"])

    def test_flask_voice_agent_endpoints_and_existing_chatbot_preserved(self):
        from app import app

        client = app.test_client()
        sid = "unit_test_stage3_flask"

        # Empty input validation
        bad = client.post("/api/voice-agent/turn", json={"message": "", "session_id": sid})
        self.assertEqual(bad.status_code, 400)

        # Turn 1
        r1 = client.post(
            "/api/voice-agent/turn",
            json={"message": "Plan a 4 day trip to Araku within 18000", "language": "en-IN", "session_id": sid},
        )
        self.assertEqual(r1.status_code, 200)
        d1 = r1.get_json()
        self.assertTrue(d1["success"])
        self.assertEqual(d1["active_plan"]["days"], 4)
        self.assertEqual(d1["active_plan"]["budget"], 18000)

        # Memory check
        mem_r = client.get(f"/api/voice-agent/memory?session_id={sid}")
        self.assertEqual(mem_r.status_code, 200)
        mem_d = mem_r.get_json()
        self.assertTrue(mem_d["success"])
        self.assertTrue(mem_d["saved_plans"])
        plan_id = mem_d["saved_plans"][0]["plan_id"]

        # Continue check
        cont_r = client.post("/api/voice-agent/continue", json={"session_id": sid, "plan_id": plan_id})
        self.assertEqual(cont_r.status_code, 200)
        self.assertEqual(cont_r.get_json()["active_plan"]["plan_id"], plan_id)

        # Reset check
        rst_r = client.post("/api/voice-agent/reset", json={"session_id": sid, "keep_preferences": False})
        self.assertEqual(rst_r.status_code, 200)
        self.assertIsNone(rst_r.get_json()["active_plan"])

        # Existing chatbot & homepage still intact
        home_r = client.get("/")
        self.assertEqual(home_r.status_code, 200)
        chat_r = client.post("/api/chatbot", json={"message": "3 day trip plan", "destination": "Araku", "days": 3, "budget": 15000})
        self.assertEqual(chat_r.status_code, 200)
        self.assertIn("reply", chat_r.get_json())


class TestStage4LuxuryConciergeAndMutations(unittest.TestCase):
    """Stage 4: End-to-end voice navigation, follow-up stays/dining/rides, mutations & safety."""

    def test_vizag_to_kakinada_full_concierge_journey(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            sid = "kakinada-journey"

            # 1. User speaks full natural request on homepage -> navigates to planner results
            t1 = orchestrate_voice_turn(
                "I want to go from Visakhapatnam to Kakinada for a duration of two days with three of my friends",
                session_id=sid,
                page_context={"path": "/", "on_results": False},
                memory_path=mem_path,
            )
            self.assertTrue(t1["success"])
            self.assertEqual(t1["active_plan"]["starting_city"], "Visakhapatnam")
            self.assertEqual(t1["active_plan"]["destination"], "Kakinada")
            self.assertEqual(t1["active_plan"]["days"], 2)
            self.assertEqual(t1["active_plan"]["travelers"], 4)
            self.assertIsNotNone(t1.get("client_action"))
            self.assertEqual(t1["client_action"]["type"], "navigate_planner")
            self.assertEqual(t1["client_action"]["params"]["target_state"], "Kakinada")
            self.assertEqual(t1["client_action"]["params"]["travelers"], 4)

            # 2. On results page, user asks for 3 or 4 days without repeating origin/destination/friends
            t2 = orchestrate_voice_turn(
                "How should it plan for three or four days?",
                session_id=sid,
                page_context={"path": "/planner", "on_results": True},
                memory_path=mem_path,
            )
            self.assertTrue(t2["success"])
            self.assertEqual(t2["active_plan"]["destination"], "Kakinada")
            self.assertEqual(t2["active_plan"]["travelers"], 4)
            self.assertEqual(t2["active_plan"]["days"], 3)
            self.assertIn("4-Day Option", t2["reply"])
            self.assertIsNone(t2.get("client_action"))
            self.assertTrue(any(c.get("type") == "itinerary" for c in t2.get("cards", [])))

            # 3. Ask for best feasible stay
            t3 = orchestrate_voice_turn(
                "Select the best feasible option to stay",
                session_id=sid,
                page_context={"path": "/planner", "on_results": True},
                memory_path=mem_path,
            )
            self.assertTrue(t3["success"])
            stay_cards = [c for c in t3.get("cards", []) if c.get("type") == "stays"]
            self.assertTrue(stay_cards)
            self.assertTrue(stay_cards[0]["items"])

            # 4. Ask for dining
            t4 = orchestrate_voice_turn(
                "Or for dining options",
                session_id=sid,
                page_context={"path": "/planner", "on_results": True},
                memory_path=mem_path,
            )
            self.assertTrue(t4["success"])
            self.assertTrue(any(c.get("type") == "dining" for c in t4.get("cards", [])))

            # 5. Ask to book a ride or cab (4 travelers should filter out 1-seat bikes)
            t5 = orchestrate_voice_turn(
                "Book a cab to Coringa",
                session_id=sid,
                page_context={"path": "/planner", "on_results": True},
                memory_path=mem_path,
            )
            self.assertTrue(t5["success"])
            ride_cards = [c for c in t5.get("cards", []) if c.get("type") == "rides"]
            self.assertTrue(ride_cards)
            vehicles = [it["vehicle"].lower() for it in ride_cards[0]["items"]]
            self.assertNotIn("bike", vehicles)

    def test_clarification_mutations_confirmation_and_analytics(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            sid = "concierge-mutations"

            # Clarification when destination missing
            q = orchestrate_voice_turn("Find me a good hotel", session_id=sid, memory_path=mem_path)
            self.assertIn("Which destination", q["reply"])

            # User supplies missing city -> executes stay search
            ans = orchestrate_voice_turn("In Araku", session_id=sid, memory_path=mem_path)
            self.assertTrue(any(c.get("type") == "stays" for c in ans.get("cards", [])))

            # Dynamic mutations
            rep = orchestrate_voice_turn("Replace the expensive hotel", session_id=sid, memory_path=mem_path)
            self.assertTrue(any(c.get("type") == "stays" for c in rep.get("cards", [])))

            adv = orchestrate_voice_turn("Add adventure activities", session_id=sid, memory_path=mem_path)
            self.assertIn("Added", adv["reply"])

            wx = orchestrate_voice_turn("Reorganize my itinerary for rain weather", session_id=sid, memory_path=mem_path)
            self.assertTrue(wx["active_plan"].get("last_weather"))

            # Analytics & Currency
            an = orchestrate_voice_turn("Show travel analytics insights", session_id=sid, memory_path=mem_path)
            self.assertTrue(any(c.get("type") == "analytics" for c in an.get("cards", [])))

            fx = orchestrate_voice_turn("Convert 20000 INR to USD", session_id=sid, memory_path=mem_path)
            self.assertIn("USD", fx["reply"])

            # Confirmation gate before Trip Diary write
            cf = orchestrate_voice_turn("Save this trip to Trip Diary", session_id=sid, memory_path=mem_path)
            self.assertTrue(any(c.get("type") == "confirmation" for c in cf.get("cards", [])))
            cn = orchestrate_voice_turn("Cancel", session_id=sid, memory_path=mem_path)
            self.assertIn("Cancelled", " ".join(t["step"] for t in cn["tasks"]))

    def test_universal_destinations_anywhere(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")

            # Non-hardcoded origin + destination ("Pune to Lonavala")
            r1 = orchestrate_voice_turn(
                "Plan a 3 day trip from Pune to Lonavala with 2 friends",
                session_id="u1",
                memory_path=mem_path,
            )
            self.assertEqual(r1["active_plan"]["starting_city"], "Pune")
            self.assertEqual(r1["active_plan"]["destination"], "Lonavala")
            self.assertEqual(r1["active_plan"]["travelers"], 3)
            self.assertEqual(r1["client_action"]["params"]["target_state"], "Lonavala")

            # Shorthand without "from" for a State ("Hyderabad to Goa for 4 days" -> picks top Goa spot)
            r2 = orchestrate_voice_turn(
                "Hyderabad to Goa for 4 days",
                session_id="u2",
                memory_path=mem_path,
            )
            self.assertEqual(r2["active_plan"]["starting_city"], "Hyderabad")
            self.assertTrue(r2["active_plan"]["destination"])
            self.assertEqual(r2["active_plan"]["days"], 4)

            # Shorthand without "from" for a City ("Bengaluru to Mysore for 3 days")
            r2b = orchestrate_voice_turn(
                "Bengaluru to Mysore for 3 days",
                session_id="u2b",
                memory_path=mem_path,
            )
            self.assertIn(r2b["active_plan"]["starting_city"], ("Bangalore", "Bengaluru"))
            self.assertEqual(r2b["active_plan"]["destination"], "Mysore")
            self.assertEqual(r2b["active_plan"]["days"], 3)

            # Arbitrary prepositional city not in static list: "Visit Gokarna for 2 days"
            r3 = orchestrate_voice_turn(
                "I want to visit Gokarna for 2 days",
                session_id="u3",
                memory_path=mem_path,
            )
            self.assertEqual(r3["active_plan"]["destination"], "Gokarna")
            self.assertTrue(any(c.get("type") == "stays" for c in r3.get("cards", [])))

            # Small town / mandal (not in destinations.csv): must keep real town name, NOT "Historic District of ..."
            r4 = orchestrate_voice_turn(
                "Plan a 2 day trip from Rajahmundry to Amalapuram with 2 friends",
                session_id="u4",
                memory_path=mem_path,
            )
            self.assertEqual(r4["active_plan"]["starting_city"], "Rajahmundry")
            self.assertEqual(r4["active_plan"]["destination"], "Amalapuram")
            self.assertEqual(r4["client_action"]["params"]["target_state"], "Amalapuram")

            # Local beach / neighborhood area: "at Rushikonda Beach" / "to Rushikonda Beach"
            r5 = orchestrate_voice_turn(
                "Find stays at Rushikonda Beach for 2 days",
                session_id="u5",
                memory_path=mem_path,
            )
            self.assertEqual(r5["active_plan"]["destination"], "Rushikonda Beach")
            self.assertTrue(any(c.get("type") == "stays" for c in r5.get("cards", [])))

            # Hill village: "Lambasingi"
            r6 = orchestrate_voice_turn(
                "Suggest dining in Lambasingi",
                session_id="u6",
                memory_path=mem_path,
            )
            self.assertEqual(r6["active_plan"]["destination"], "Lambasingi")
            self.assertTrue(any(c.get("type") == "dining" for c in r6.get("cards", [])))

            # Real natural STT phrasing: "to <Dest> from <Origin>", filler words, "3 traveles", budget range, and new route while on_results=True
            r7 = orchestrate_voice_turn(
                "hi I want to go to Visakhapatnam from Kakinada for 3 traveles with a total budget of approx between 20000 and 25000 so show me the best space what should I do within those days everything",
                session_id="u4",
                page_context={"path": "/planner", "on_results": True},
                memory_path=mem_path,
            )
            self.assertEqual(r7["active_plan"]["starting_city"], "Kakinada")
            self.assertEqual(r7["active_plan"]["destination"], "Visakhapatnam")
            self.assertEqual(r7["active_plan"]["travelers"], 3)
            self.assertEqual(r7["active_plan"]["budget"], 25000)
            self.assertEqual(r7["client_action"]["type"], "navigate_planner")

            # STT joined range ("2025000" without lakh)
            parsed_stt = parse_voice_intent("Plan trip from Visakhapatnam to Kakinada budget almost about like 2025000")
            self.assertEqual(parsed_stt["budget"], 25000)

    def test_auto_language_matching_and_steps(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")

            # Transmitting Telugu even when UI language defaults to en-IN -> replies & speaks in Telugu
            te = orchestrate_voice_turn(
                "అరకు 3 రోజులు 15000 బడ్జెట్ ట్రిప్ ప్లాన్",
                language="en-IN",
                session_id="lang-te",
                memory_path=mem_path,
            )
            self.assertEqual(te["language"], "te-IN")
            self.assertIn("తెలుగు", te["reply"])
            self.assertIn("రోజులు", te["reply"])
            self.assertTrue(te["tasks"])

            # Transmitting Hindi even when UI language defaults to en-IN -> replies & speaks in Hindi
            hi = orchestrate_voice_turn(
                "जयपुर में खाने की अच्छी जगहें बताएं",
                language="en-IN",
                session_id="lang-hi",
                memory_path=mem_path,
            )
            self.assertEqual(hi["language"], "hi-IN")
            self.assertIn("भोजन", hi["reply"])
            self.assertTrue(hi["tasks"])

    def test_goa_from_visakhapatnam_long_conversational_sentence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            res = orchestrate_voice_turn(
                "planning to go for a trip to Goa from Visakhapatnam of a total budget of around 50000 and for a duration of 3 days with 3 of my friends so suggest me the best hotels to stay and all",
                session_id="goa-vizag",
                memory_path=mem_path,
            )
            self.assertTrue(res["success"])
            self.assertEqual(res["active_plan"]["starting_city"], "Visakhapatnam")
            self.assertEqual(res["active_plan"]["destination"], "Goa")
            self.assertEqual(res["active_plan"]["days"], 3)
            self.assertEqual(res["active_plan"]["travelers"], 4)
            self.assertEqual(res["active_plan"]["budget"], 50000)
            self.assertEqual(res["client_action"]["params"]["starting_city"], "Visakhapatnam")
            self.assertEqual(res["client_action"]["params"]["target_state"], "Goa")

            # Combined prompt (plan + stays + famous dishes + activities) MUST still navigate & persist all reference cards
            comb = orchestrate_voice_turn(
                "okay so I am planning a trip from Visakhapatnam to Goa with a budget of 50000 for duration of 3 days with three friends so plan accordingly give me the best suitable stays or hotels and famous dishes to try over there and what all can I do in on those 3 days",
                session_id="goa-combined",
                memory_path=mem_path,
            )
            self.assertEqual(comb["active_plan"]["destination"], "Goa")
            self.assertEqual(comb["client_action"]["type"], "navigate_planner")
            card_types = {c.get("type") for c in comb.get("cards", [])}
            self.assertTrue({"itinerary", "stays", "dining"}.issubset(card_types))
            self.assertIn("Feasible stay picks", comb["reply"])
            mem_hist = load_memory(session_id="goa-combined", memory_path=mem_path)["history"]
            self.assertTrue(mem_hist[-1].get("cards"))

            # Local hop while on Goa trip ("not like 4 day trip, local travel like Rapido/Uber from Baga Beach to Chapora Fort")
            hop = orchestrate_voice_turn(
                "no I just want to go from Baga Beach to chapora Fort to visit it's not like 4 day trip I want to go on a local travel like Rapid over kind of things so give relatedly",
                session_id="goa-combined",
                page_context={"path": "/planner", "on_results": True},
                memory_path=mem_path,
            )
            self.assertTrue(hop["success"])
            self.assertIsNone(hop.get("client_action"))
            self.assertEqual(hop["active_plan"]["destination"], "Goa")
            hop_cards = [c for c in hop.get("cards", []) if c.get("type") == "rides"]
            self.assertTrue(hop_cards)
            self.assertIn("Baga Beach", hop_cards[0]["title"])
            self.assertIn("Chapora Fort", hop_cards[0]["title"])
            providers = " ".join(it["provider"].lower() for it in hop_cards[0]["items"])
            self.assertIn("rapido", providers)
            self.assertNotIn("stays", {c.get("type") for c in hop.get("cards", [])})

    def test_days_stay_verb_and_traveler_natural_phrasing(self):
        # Days parsing: "2 nights and 3 days" -> 3, "a couple of days" -> 2 (and does NOT force travelers=2!)
        p1 = parse_voice_intent("I wanna stay in Goa for 2 nights and 3 days with 3 friends")
        self.assertEqual(p1["days"], 3)
        self.assertEqual(p1["travelers"], 4)
        self.assertFalse(p1["is_hotel"])
        self.assertTrue(p1["is_plan"])

        p2 = parse_voice_intent("Solo trip to Araku for a couple of days")
        self.assertEqual(p2["days"], 2)
        self.assertEqual(p2["travelers"], 1)

        # Travelers parsing: family of 5, 2 adults and 2 kids, with my wife, 4 of us, 4 friends
        self.assertEqual(parse_voice_intent("Trip to Ooty for family of 5")["travelers"], 5)
        self.assertEqual(parse_voice_intent("Trip to Goa for 2 adults and 2 kids")["travelers"], 4)
        self.assertEqual(parse_voice_intent("Planning to Munnar with my wife")["travelers"], 2)
        self.assertEqual(parse_voice_intent("Plan trip for 4 of us to Jaipur")["travelers"], 4)
        self.assertEqual(parse_voice_intent("4 friends going to Coorg")["travelers"], 4)

        # Relative days extension: 3 + 2 = 5
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            t1 = orchestrate_voice_turn("Plan 3 day trip to Goa for 4 of us", session_id="ext-1", memory_path=mem_path)
            self.assertEqual(t1["active_plan"]["days"], 3)
            self.assertEqual(t1["active_plan"]["travelers"], 4)
            t2 = orchestrate_voice_turn("Extend the trip by 2 days", session_id="ext-1", memory_path=mem_path)
            self.assertEqual(t2["active_plan"]["days"], 5)
            self.assertEqual(t2["active_plan"]["travelers"], 4)

    def test_local_cab_search_comparison_and_auto_open(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            res = orchestrate_voice_turn(
                "Search for the local cabs from Bangalore Palace to ISKCON Temple",
                session_id="blr-cabs",
                memory_path=mem_path,
            )
            self.assertTrue(res["success"])
            self.assertEqual(res["active_plan"]["destination"], "Bangalore")
            ride_cards = [c for c in res.get("cards", []) if c.get("type") == "rides"]
            self.assertTrue(ride_cards)
            card = ride_cards[0]
            self.assertIn("Bangalore Palace", card["title"])
            self.assertIn("Iskcon Temple", card["title"])
            providers = {it["provider"].lower() for it in card["items"]}
            self.assertTrue({"rapido", "ola", "uber"}.issubset(providers))
            self.assertNotIn("lyft", providers)
            for it in card["items"]:
                self.assertNotIn("$", it["price"])
            self.assertTrue(card["items"][0].get("is_lowest"))
            self.assertIsNotNone(card.get("lowest_pick"))
            self.assertEqual(card["lowest_pick"]["provider"], card["items"][0]["provider"])
            self.assertIn("Lowest Feasible", res["reply"])
            self.assertIsNotNone(res.get("client_action"))
            self.assertEqual(res["client_action"]["type"], "open_ride")
            self.assertTrue(res["client_action"]["best_url"])
            self.assertGreaterEqual(len(res["client_action"]["urls"]), 2)

    def test_vizag_to_bangalore_50k_budget_fit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            res = orchestrate_voice_turn(
                "I am planning a trip from Visakhapatnam to Bangalore for a duration of 3 days with three friends of mine of total budget 50000 rupees",
                session_id="blr-50k",
                memory_path=mem_path,
            )
            self.assertTrue(res["success"])
            ap = res["active_plan"]
            self.assertEqual(ap["starting_city"], "Visakhapatnam")
            self.assertEqual(ap["destination"], "Bangalore")
            self.assertEqual(ap["days"], 3)
            self.assertEqual(ap["travelers"], 4)
            self.assertEqual(ap["budget"], 50000)
            self.assertLessEqual(ap["estimated_total"], 50000)
            self.assertTrue(ap["within_budget"])
            self.assertGreaterEqual(len(ap["recommended_stays"]), 2)
            for stay in ap["recommended_stays"]:
                self.assertNotIn("Oberoi", stay["name"])

            # Spoken word/space/lakh budgets, "with my 3 friends", and update commands
            p_word = parse_voice_intent("Plan a trip from Visakhapatnam to Bangalore for 3 days with my 3 friends budget fifty thousand rupees")
            self.assertEqual(p_word["travelers"], 4)
            self.assertEqual(p_word["budget"], 50000)
            p_sp = parse_voice_intent("Plan a trip from Vizag to Bengaluru for 3 days with 3 friends total budget 50 000 rupees")
            self.assertEqual(p_sp["budget"], 50000)
            p_lakh = parse_voice_intent("Going from Hyderabad to Goa for four days budget 1.5 lakh")
            self.assertEqual(p_lakh["budget"], 150000)
            p_inc = parse_voice_intent("Increase budget to 60 thousand")
            self.assertIsNone(p_inc["destination"])
            self.assertEqual(p_inc["budget"], 60000)
            p_pax = parse_voice_intent("Change travelers to 5")
            self.assertEqual(p_pax["travelers"], 5)
            self.assertEqual(parse_voice_intent("plan for three days")["days"], 3)
            self.assertEqual(parse_voice_intent("plan for tree days")["days"], 3)
            self.assertEqual(parse_voice_intent("trip to Bangalore duration of three")["days"], 3)

            # Page chatbot /api/chatbot also honors spoken/typed "plan for three days" even if form had days=4
            from utils.ai_chatbot import get_ai_chat_response
            cb = get_ai_chat_response("plan for three days", destination="Bangalore", days=4, travelers=4, budget=50000)
            self.assertIn("3-Day", cb["reply"])
            self.assertNotIn("Day 4", cb["reply"])

    def test_zero_discrepancy_new_trip_isolation_and_explicit_city_ride(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            sid = "iso-check"
            t1 = orchestrate_voice_turn(
                "Plan a 5 day trip from Hyderabad to Goa for 6 travelers budget 90000",
                session_id=sid,
                memory_path=mem_path,
            )
            self.assertEqual(t1["active_plan"]["days"], 5)
            self.assertEqual(t1["active_plan"]["travelers"], 6)

            # Starting a new trip to Araku without specifying days/pax/budget must NOT bleed 5 days / 6 travelers from Goa
            t2 = orchestrate_voice_turn(
                "Plan a trip to Araku",
                session_id=sid,
                memory_path=mem_path,
            )
            self.assertEqual(t2["active_plan"]["destination"], "Araku")
            self.assertEqual(t2["active_plan"]["days"], 3)
            self.assertEqual(t2["active_plan"]["travelers"], 2)

            # Explicit city in a cab command overrides previous destination context ("Araku" -> "Bangalore")
            t3 = orchestrate_voice_turn(
                "Search for the local cabs from Bangalore Palace to ISKCON Temple",
                session_id=sid,
                memory_path=mem_path,
            )
            ride_cards = [c for c in t3.get("cards", []) if c.get("type") == "rides"]
            self.assertTrue(ride_cards)
            self.assertIn("Bangalore", ride_cards[0]["subtitle"])
            self.assertEqual(ride_cards[0]["lowest_pick"]["provider"], "Rapido")


if __name__ == "__main__":
    unittest.main()
