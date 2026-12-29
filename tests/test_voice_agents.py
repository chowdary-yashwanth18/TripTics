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
            self.assertNotIn("price", stay_cards[0]["items"][0])
            self.assertTrue(stay_cards[0]["items"][0].get("rating"))
            self.assertNotIn("/night", t3["reply"])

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

    def test_local_ride_seat_feasibility_for_1_3_4_members(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")

            r1 = orchestrate_voice_turn(
                "check local rides from rk beach to radisson blue hotel for 1 member",
                session_id="rk-1",
                memory_path=mem_path,
            )
            c1 = [c for c in r1["cards"] if c["type"] == "rides"][0]
            self.assertEqual(r1["active_plan"]["destination"], "Visakhapatnam")
            self.assertFalse(any(c["type"] == "stays" for c in r1["cards"]))
            self.assertEqual(c1["lowest_pick"]["vehicle"], "Bike")

            r3 = orchestrate_voice_turn(
                "check local rides from rk beach to radisson blue hotel for 3 members",
                session_id="rk-3",
                memory_path=mem_path,
            )
            c3 = [c for c in r3["cards"] if c["type"] == "rides"][0]
            self.assertEqual(c3["lowest_pick"]["vehicle"], "Auto")
            self.assertNotIn("bike", " ".join(it["vehicle"].lower() for it in c3["items"]))

            r4 = orchestrate_voice_turn(
                "check local rides from rk beach to radisson blue hotel for 4 members",
                session_id="rk-4",
                memory_path=mem_path,
            )
            c4 = [c for c in r4["cards"] if c["type"] == "rides"][0]
            self.assertEqual(c4["lowest_pick"]["vehicle"], "Cab Economy")
            v4 = [it["vehicle"].lower() for it in c4["items"]]
            self.assertNotIn("bike", v4)
            self.assertNotIn("auto", v4)

            # Arbitrary group sizes (5, 8, 15 members): multi-vehicle fleet sizing + single XL option
            r5 = orchestrate_voice_turn(
                "check local rides from rk beach to radisson blue hotel for 5 members",
                session_id="rk-5",
                memory_path=mem_path,
            )
            c5 = [c for c in r5["cards"] if c["type"] == "rides"][0]
            self.assertEqual(c5["lowest_pick"]["vehicle"], "2× Auto")
            self.assertTrue(any(it["vehicle"] == "XL" for it in c5["items"]))

            r8 = orchestrate_voice_turn(
                "check local rides from rk beach to radisson blue hotel for 8 members",
                session_id="rk-8",
                memory_path=mem_path,
            )
            c8 = [c for c in r8["cards"] if c["type"] == "rides"][0]
            self.assertEqual(c8["lowest_pick"]["vehicle"], "2× Cab Economy")
            self.assertIn("Check Live Fare", c8["lowest_pick"]["price"])
            self.assertNotIn("price_inr", c8["lowest_pick"])
            self.assertTrue(all("₹" not in it["price"] for it in c8["items"]))

            r15 = orchestrate_voice_turn(
                "check local rides from rk beach to radisson blue hotel for fifteen members",
                session_id="rk-15",
                memory_path=mem_path,
            )
            c15 = [c for c in r15["cards"] if c["type"] == "rides"][0]
            self.assertIn("15 members", c15["subtitle"])
            self.assertIn(c15["lowest_pick"]["vehicle"], ("5× Auto", "4× Cab Economy", "3× XL"))

            # Stay search with explicit budget -> rated stays + live Google Hotels launch URL
            st = orchestrate_voice_turn(
                "Find best stays in Visakhapatnam under 3000",
                session_id="vizag-stay-3k",
                memory_path=mem_path,
            )
            stay_cards = [c for c in st["cards"] if c["type"] == "stays"]
            self.assertTrue(stay_cards)
            self.assertIn("google.com/travel/hotels", stay_cards[0].get("google_hotels_url", ""))
            self.assertIn("3000", stay_cards[0]["google_hotels_url"])
            self.assertIsNotNone(st.get("client_action"))
            self.assertEqual(st["client_action"]["type"], "open_url")
            self.assertIn("google.com/travel/hotels", st["client_action"]["url"])

    def test_all_destinations_accuracy_and_no_synthetic_hotels(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")

            # Jaipur landmark ride resolution from dataset attractions (Amber Fort -> Hawa Mahal) for 6 members
            jp = orchestrate_voice_turn(
                "check local rides from Amber Fort to Hawa Mahal for 6 members",
                session_id="jp-ride-6",
                memory_path=mem_path,
            )
            self.assertEqual(jp["active_plan"]["destination"], "Jaipur")
            jc = [c for c in jp["cards"] if c["type"] == "rides"][0]
            self.assertEqual(jc["lowest_pick"]["vehicle"], "2× Auto")
            self.assertTrue(any(it["vehicle"] == "XL" for it in jc["items"]))

            # Tokyo international 5-member seat capacity check (6-seat Toyota Alphard Van vs 2x 4-seat taxis)
            tk = orchestrate_voice_turn(
                "check local rides from Shibuya to Shinjuku in Tokyo for 5 members",
                session_id="tk-ride-5",
                memory_path=mem_path,
            )
            tc = [c for c in tk["cards"] if c["type"] == "rides"][0]
            self.assertEqual(tc["lowest_pick"]["vehicle"], "Premium Executive Alphard")

            # Munnar stay budget query -> real curated stays + live Google Hotels search URL
            mn = orchestrate_voice_turn(
                "Find best stays in Munnar under 3500",
                session_id="mn-stay",
                memory_path=mem_path,
            )
            mc = [c for c in mn["cards"] if c["type"] == "stays"][0]
            self.assertTrue(mc["items"])
            self.assertIn("google.com/travel/hotels", mc["google_hotels_url"])
            self.assertIn("Munnar", mc["google_hotels_url"])
            self.assertIn("3500", mc["google_hotels_url"])

            # Small town without curated stays -> never invent fake "Grand Hotel" / "Comfort Inn", defer to Google Hotels
            am = orchestrate_voice_turn(
                "Find best stays in Amalapuram under 2500",
                session_id="am-stay",
                memory_path=mem_path,
            )
            ac = [c for c in am["cards"] if c["type"] == "stays"][0]
            self.assertEqual(ac["items"], [])
            self.assertNotIn("Grand Hotel", am["reply"])
            self.assertIn("google.com/travel/hotels", ac["google_hotels_url"])
            self.assertEqual(am["client_action"]["type"], "open_url")

    def test_simhachalam_to_cmr_mall_real_road_distance_and_no_fake_prices(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            res = orchestrate_voice_turn(
                "I am looking for local cab services from Simhachalam to CMR Shopping Mall",
                session_id="simh-cmr",
                memory_path=mem_path,
            )
            self.assertEqual(res["active_plan"]["destination"], "Visakhapatnam")
            cards = [c for c in res["cards"] if c["type"] == "rides"]
            self.assertTrue(cards)
            card = cards[0]
            self.assertIn("Simhachalam", card["title"])
            self.assertIn("Cmr Shopping Mall", card["title"])
            self.assertTrue(card["items"])
            self.assertTrue(all("₹" not in it["price"] for it in card["items"]))
            self.assertTrue(card.get("compare_urls"))
            self.assertIn(card.get("route_source"), ("google_routes", "google_places_osrm", "osm_osrm", "unverified"))
            if card.get("distance_verified"):
                # Google Places pins: Simhachalam (17.771, 83.236) -> CMR Shopping Mall Jagadamba (17.715, 83.304) ~14.7 km
                self.assertGreaterEqual(card["distance_km"], 9.0)
                self.assertLessEqual(card["distance_km"], 16.0)
                self.assertGreaterEqual(card["duration_mins"], 20)

    def test_local_attraction_proximity_and_no_duplicates(self):
        from utils.data_loader import load_destinations
        from utils.destination_guide import get_destination_master_guide
        from utils.universal_generator import categorize_places

        df = load_destinations()
        amr = df[df["Destination"].str.lower() == "amritsar"].iloc[0]
        attrs = [a.strip() for a in str(amr["Attractions"]).split(",") if a.strip()]
        joined = " | ".join(attrs)
        self.assertNotIn("Thunder Zone", joined)
        self.assertNotIn("Bliss Aqua World", joined)
        self.assertEqual(sum(1 for a in attrs if "harmandir" in a.lower()), 1)
        self.assertEqual(sum(1 for a in attrs if "wagah" in a.lower()), 1)
        self.assertIn("Harike Wetland & Bird Sanctuary", attrs)
        self.assertIn("Suncity Amusement & Water Park", attrs)

        cat = categorize_places(attrs)
        flat = [p for plist in cat.values() for p in plist]
        self.assertEqual(len(flat), len(attrs))

        # Check Shillong, Hyderabad, Kurnool, and Visakhapatnam out-of-range cleanups
        row_map = {r["Destination"].lower(): str(r["Attractions"]) for _, r in df.iterrows()}
        self.assertNotIn("Thrill Valley", row_map["shillong"])
        self.assertNotIn("Ethipothala", row_map["hyderabad"])
        self.assertNotIn("Srisailam", row_map["kurnool"])
        self.assertNotIn("Borra Caves", row_map["visakhapatnam"])

        hyd_guide = get_destination_master_guide("Hyderabad", "Telangana", 3)
        self.assertEqual(hyd_guide["tourist_spots"].get("waterfalls", []), [])
        viz_guide = get_destination_master_guide("Visakhapatnam", "Andhra Pradesh", 3)
        viz_falls = " ".join(x.get("name", "") for x in viz_guide["tourist_spots"].get("waterfalls", []))
        self.assertNotIn("Chaparai", viz_falls)
        self.assertNotIn("Kothapalli", viz_falls)

    def test_strict_passenger_extraction_context_memory_and_validation(self):
        from utils.agents.orchestrator import _extract_passenger_details

        # Test 1-4 strict passenger extraction rules & homophone/filler resilience
        self.assertEqual(_extract_passenger_details("There are four of us.")["passenger_count"], 4)
        self.assertEqual(_extract_passenger_details("I am travelling with three friends.")["passenger_count"], 4)
        self.assertEqual(_extract_passenger_details("I am travelling with four friends.")["passenger_count"], 5)
        self.assertEqual(_extract_passenger_details("Me and four friends.")["passenger_count"], 5)
        self.assertEqual(_extract_passenger_details("Me and for friends.")["passenger_count"], 5)
        self.assertEqual(_extract_passenger_details("Four people including me.")["passenger_count"], 4)
        self.assertEqual(_extract_passenger_details("Three friends including me.")["passenger_count"], 3)
        self.assertEqual(_extract_passenger_details("Book a cab for five people.")["passenger_count"], 5)
        self.assertEqual(_extract_passenger_details("We need transportation for two people.")["passenger_count"], 2)
        corr = _extract_passenger_details("Actually, make it three.")
        self.assertEqual(corr["passenger_count"], 3)
        self.assertTrue(corr["is_correction"])

        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")

            # Structured extraction test
            ex = orchestrate_voice_turn(
                "I am in Bangalore and want to travel from Jawaharlal Nehru Planetarium to ISKCON Temple. There are four of us. Find the cheapest ride.",
                session_id="ride-struct",
                memory_path=mem_path,
            )
            se = ex["structured_extraction"]
            self.assertEqual(se["city"], "Bangalore")
            self.assertEqual(se["pickup_location"], "Jawaharlal Nehru Planetarium")
            self.assertIn("Iskcon Temple", se["destination"])
            self.assertEqual(se["passenger_count"], 4)
            self.assertEqual(se["budget_preference"], "lowest_price")
            self.assertEqual(se["preferred_providers"], ["Uber", "Ola", "Rapido"])
            c_ex = [c for c in ex["cards"] if c["type"] == "rides"][0]
            self.assertNotIn("bike", " ".join(it["vehicle"].lower() for it in c_ex["items"]))
            self.assertNotIn("auto", " ".join(it["vehicle"].lower() for it in c_ex["items"]))

            # Multi-turn conversation with Pre-Execution Validation -> "Four." -> Follow-up -> Correction -> Test 7 dest update
            sid = "ride-ctx"
            t1 = orchestrate_voice_turn(
                "I want to travel from Jawaharlal Nehru Planetarium to ISKCON Temple.",
                session_id=sid,
                memory_path=mem_path,
            )
            self.assertFalse(any(c["type"] == "rides" for c in t1["cards"]))
            self.assertIn("how many", t1["reply"].lower())

            t2 = orchestrate_voice_turn("Four.", session_id=sid, memory_path=mem_path)
            c_t2 = [c for c in t2["cards"] if c["type"] == "rides"][0]
            self.assertEqual(t2["ride_state"]["passenger_count"], 4)
            self.assertEqual(c_t2["lowest_pick"]["vehicle"], "Cab Economy")
            self.assertIn("4 passengers", t2["speech_text"])

            t3 = orchestrate_voice_turn("Find the cheapest available option.", session_id=sid, memory_path=mem_path)
            self.assertEqual(t3["ride_state"]["passenger_count"], 4)
            self.assertEqual(t3["ride_state"]["pickup_location"], "Jawaharlal Nehru Planetarium")
            self.assertTrue(any(c["type"] == "rides" for c in t3["cards"]))

            # Correction updates passenger count to 3 immediately (Auto now feasible!)
            t4 = orchestrate_voice_turn("Actually, there are only three of us.", session_id=sid, memory_path=mem_path)
            self.assertEqual(t4["ride_state"]["passenger_count"], 3)
            c_t4 = [c for c in t4["cards"] if c["type"] == "rides"][0]
            self.assertEqual(c_t4["lowest_pick"]["vehicle"], "Auto")

            # Test 7: Change ONLY destination while keeping pickup and passenger_count locked
            t5 = orchestrate_voice_turn("Change the destination to Bangalore Palace.", session_id=sid, memory_path=mem_path)
            self.assertEqual(t5["ride_state"]["pickup_location"], "Jawaharlal Nehru Planetarium")
            self.assertEqual(t5["ride_state"]["destination"], "Bangalore Palace")
            self.assertEqual(t5["ride_state"]["passenger_count"], 3)
            c_t5 = [c for c in t5["cards"] if c["type"] == "rides"][0]
            self.assertIn("Bangalore Palace", c_t5["title"])

            # Test 5 & Test 6 cold-start Planetarium -> ISKCON + make sure all four travel
            t_test5 = orchestrate_voice_turn(
                "Find a cab for four people from the Planetarium to ISKCON Temple.",
                session_id="ride-test5",
                memory_path=mem_path,
            )
            self.assertEqual(t_test5["ride_state"]["city"], "Bangalore")
            self.assertEqual(t_test5["ride_state"]["pickup_location"], "Jawaharlal Nehru Planetarium")
            self.assertEqual(t_test5["ride_state"]["passenger_count"], 4)
            t_test6 = orchestrate_voice_turn(
                "Find the cheapest option, but make sure all four of us can travel.",
                session_id="ride-test5",
                memory_path=mem_path,
            )
            c_test6 = [c for c in t_test6["cards"] if c["type"] == "rides"][0]
            self.assertEqual(t_test6["ride_state"]["passenger_count"], 4)
            self.assertEqual(c_test6["lowest_pick"]["vehicle"], "Cab Economy")

            # Low-confidence STT triggers passenger count confirmation gate before executing ride search
            t_low = orchestrate_voice_turn(
                "Find a cab for four people from the Planetarium to ISKCON Temple.",
                session_id="ride-lowconf",
                stt_confidence=0.40,
                memory_path=mem_path,
            )
            self.assertFalse(any(c["type"] == "rides" for c in t_low["cards"]))
            self.assertIn("is that correct", t_low["reply"].lower())
            t_yes = orchestrate_voice_turn("Yes", session_id="ride-lowconf", memory_path=mem_path)
            self.assertEqual(t_yes["ride_state"]["passenger_count"], 4)
            self.assertTrue(t_yes["ride_state"]["passenger_confirmed"])
            self.assertTrue(any(c["type"] == "rides" for c in t_yes["cards"]))

            # Ambiguous landmark without city triggers location disambiguation
            t_amb = orchestrate_voice_turn("Find a ride to the Planetarium", session_id="ride-amb", memory_path=mem_path)
            self.assertFalse(any(c["type"] == "rides" for c in t_amb["cards"]))
            self.assertIn("bengaluru", t_amb["reply"].lower())

    def test_direct_cab_services_launch_three_tabs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            for prompt in (
                "Open cab services",
                "Show me cab services in Hyderabad",
                "Open rapido uber and ola in three different tabs",
            ):
                res = orchestrate_voice_turn(prompt, session_id=f"direct-{hash(prompt)}", memory_path=mem_path)
                self.assertTrue(res["success"])
                ride_cards = [c for c in res.get("cards", []) if c.get("type") == "rides"]
                self.assertTrue(ride_cards, f"Expected rides card for: {prompt}")
                card = ride_cards[0]
                self.assertEqual(len(card.get("launch_tabs", [])), 3)
                provs = {t["provider"].lower() for t in card["launch_tabs"]}
                self.assertEqual(provs, {"rapido", "ola", "uber"})
                self.assertIsNotNone(res.get("client_action"))
                self.assertEqual(res["client_action"]["type"], "open_ride")
                self.assertEqual(len(res["client_action"]["urls"]), 3)

    def test_worldwide_town_district_city_state_country_accuracy(self):
        from utils.geography import get_distance_details

        # Geography must not collide substring names (e.g. "Prayagraj" != "Agra")
        pv = get_distance_details("Prayagraj", "Varanasi")
        self.assertTrue(pv["verified"])
        self.assertLessEqual(pv["distance_km"], 180)
        self.assertGreaterEqual(pv["distance_km"], 100)

        with tempfile.TemporaryDirectory() as tmpdir:
            mem_path = os.path.join(tmpdir, "mem.json")
            # Sequential same-session queries across countries/states/towns must NOT leak previous city!
            syd = orchestrate_voice_turn(
                "Find cabs from Opera House to Bondi Beach in Sydney",
                session_id="global-seq",
                memory_path=mem_path,
            )
            sc = [c for c in syd["cards"] if c["type"] == "rides"][0]
            self.assertEqual(syd["ride_state"]["city"], "Sydney")
            self.assertNotIn("rapido", " ".join(it["provider"].lower() for it in sc["items"]))
            self.assertIn("uber", {it["provider"].lower() for it in sc["items"]})

            par = orchestrate_voice_turn(
                "Cabs from Eiffel Tower to Louvre Museum in Paris",
                session_id="global-seq",
                memory_path=mem_path,
            )
            pc = [c for c in par["cards"] if c["type"] == "rides"][0]
            self.assertEqual(par["ride_state"]["city"], "Paris")
            self.assertTrue({"bolt", "uber", "free now"}.issubset({it["provider"].lower() for it in pc["items"]}))

            tx = orchestrate_voice_turn(
                "Cabs from Austin to San Antonio",
                session_id="global-seq",
                memory_path=mem_path,
            )
            tc = [c for c in tx["cards"] if c["type"] == "rides"][0]
            self.assertIn("lyft", {it["provider"].lower() for it in tc["items"]})
            if tc.get("distance_verified"):
                self.assertGreaterEqual(tc["distance_km"], 115.0)
                self.assertLessEqual(tc["distance_km"], 145.0)

            ap = orchestrate_voice_turn(
                "What is the distance and driving time from Amalapuram to Rajahmundry?",
                session_id="global-seq",
                memory_path=mem_path,
            )
            self.assertIn("Amalapuram", ap["reply"])
            self.assertIn("Rajahmundry", ap["reply"])
            self.assertIn("km", ap["reply"].lower())


if __name__ == "__main__":
    unittest.main()
