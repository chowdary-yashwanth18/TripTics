import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as triptics_app
from utils import trip_tracker
from utils.agents.orchestrator import orchestrate_voice_turn
from utils.agents.tool_registry import execute_registered_tool, run_gemini_concierge_turn
from utils.agents.trip_rescue import compute_trip_health
from utils.location_autocomplete import resolve_canonical_place, search_locations
from utils.travel_memory import load_memory


class TestHackathonDemoRescueAndAndhra(unittest.TestCase):
    """End-to-end validation of the 6-step Mandatory Demo, Trip Rescue, Health Monitor, Locks & Autocomplete."""

    def test_mandatory_6_step_demo_workflow_offline_orchestrator(self):
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as mf, \
             tempfile.NamedTemporaryFile(suffix=".json", delete=False) as df:
            mem_path, diary_path = mf.name, df.name
        try:
            with patch.object(trip_tracker, "DATA_FILE", diary_path):
                sid = "demo_offline_1"
                # STEP 1: Tenglish multi-slot plan
                s1 = orchestrate_voice_turn(
                    "Vizag nunchi Araku ki 3 days trip plan cheyyi, two members, 15000 rupees budget.",
                    language="en-IN",
                    session_id=sid,
                    memory_path=mem_path,
                )
                self.assertTrue(s1["success"])
                self.assertIsNotNone(s1["active_plan"])
                self.assertEqual(s1["active_plan"]["destination"], "Araku")
                self.assertEqual(s1["active_plan"]["days"], 3)
                self.assertEqual(s1["active_plan"]["travelers"], 2)
                self.assertEqual(s1["active_plan"]["budget"], 15000)

                # STEP 2: Add Borra Caves and don't remove it
                s2 = orchestrate_voice_turn(
                    "Add Borra Caves and don't remove it.",
                    language="en-IN",
                    session_id=sid,
                    memory_path=mem_path,
                )
                self.assertTrue(s2["success"])
                locked = s2["active_plan"].get("locked_attractions") or []
                self.assertTrue(any("borra caves" in a.lower() for a in locked), f"Expected Borra Caves locked, got {locked}")

                # Locked spot cannot be removed even via explicit remove tool
                rem_try = execute_registered_tool("remove_attraction", {"attraction_name": "Borra Caves"}, session_id=sid, memory_path=mem_path)
                self.assertFalse(rem_try["success"])
                self.assertTrue(rem_try.get("locked_protected"))

                # STEP 3: Unexpected ₹3,000 expense -> Trip Health Monitor flips RED / alerts rescue
                s3 = orchestrate_voice_turn(
                    "I spent an unexpected 3000 rupees.",
                    language="en-IN",
                    session_id=sid,
                    memory_path=mem_path,
                )
                self.assertTrue(s3["success"])
                self.assertIn("record_expense", s3.get("executed_tools") or [])
                h3 = s3.get("health") or compute_trip_health(session_id=sid, memory_path=mem_path)
                self.assertEqual(h3["actual_expenses"], 3000.0)
                self.assertGreater(h3["projected_total_expenditure"], h3["estimated_remaining_costs"])
                self.assertIn(h3["status"], ("ORANGE", "RED"))

                # STEP 4 & 5: Optimize without removing Borra Caves -> proposal returned, awaiting confirmation
                s4 = orchestrate_voice_turn(
                    "Optimize my trip without removing Borra Caves.",
                    language="en-IN",
                    session_id=sid,
                    memory_path=mem_path,
                )
                self.assertTrue(s4["success"])
                self.assertIn("optimize_trip", s4.get("executed_tools") or [])
                self.assertTrue(s4["cards"] and s4["cards"][0]["type"] == "rescue")
                rescue_card = s4["cards"][0]
                self.assertGreater(rescue_card["savings"], 0)
                self.assertLess(rescue_card["revised_cost"], rescue_card["original_cost"])
                self.assertTrue(any("borra caves" in p.lower() for p in rescue_card["protected_attractions"]))

                # Verify BEFORE confirmation active_plan has NOT been mutated to rescue_applied
                pre_mem = load_memory(session_id=sid, memory_path=mem_path)
                self.assertFalse(pre_mem["active_plan"].get("rescue_applied", False))

                # STEP 6: Confirm & apply -> only after confirmation!
                s6 = orchestrate_voice_turn(
                    "Yes, confirm",
                    language="en-IN",
                    session_id=sid,
                    memory_path=mem_path,
                )
                self.assertTrue(s6["success"])
                self.assertTrue(s6["active_plan"].get("rescue_applied"))
                self.assertTrue(any("borra caves" in a.lower() for a in (s6["active_plan"].get("selected_attractions") or [])))
                self.assertLess(s6["active_plan"]["estimated_total"], rescue_card["original_cost"])
        finally:
            for p in (mem_path, diary_path):
                if os.path.exists(p):
                    os.remove(p)

    def test_trip_health_status_thresholds_and_estimate_separation(self):
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as mf, \
             tempfile.NamedTemporaryFile(suffix=".json", delete=False) as df:
            mem_path, diary_path = mf.name, df.name
        try:
            with patch.object(trip_tracker, "DATA_FILE", diary_path):
                sid = "health_thresh_1"
                execute_registered_tool(
                    "create_trip_plan",
                    {"starting_city": "Visakhapatnam", "destination": "Araku", "days": 2, "travelers": 2, "budget": 35000},
                    session_id=sid,
                    memory_path=mem_path,
                )
                h_green = compute_trip_health(session_id=sid, memory_path=mem_path)
                self.assertEqual(h_green["status"], "GREEN")
                self.assertEqual(h_green["actual_expenses"], 0.0)

                # Adding an estimated transport quote must NEVER inflate actual_expenses!
                tid = trip_tracker.create_or_update_trip("Araku", "2026-12-20", "2026-12-22", travelers=2, budget=35000)
                trip_tracker.add_estimated_transport(tid, "Local Auto", 450, pickup="Araku", dropoff="Borra Caves")
                h_still_zero = compute_trip_health(session_id=sid, trip_id=tid, memory_path=mem_path)
                self.assertEqual(h_still_zero["actual_expenses"], 0.0)

                # Recording large unexpected actual spend pushes projected total > 35,000 -> RED
                execute_registered_tool(
                    "record_expense",
                    {"amount": 26000, "title": "Emergency Charter", "category": "misc", "trip_id": tid},
                    session_id=sid,
                    memory_path=mem_path,
                )
                h_red = compute_trip_health(session_id=sid, trip_id=tid, memory_path=mem_path)
                self.assertEqual(h_red["status"], "RED")
                self.assertTrue(h_red["rescue_recommended"])
                self.assertEqual(h_red["actual_expenses"], 26000.0)
        finally:
            for p in (mem_path, diary_path):
                if os.path.exists(p):
                    os.remove(p)

    def test_andhra_pradesh_autocomplete_and_guest_export_isolation(self):
        self.assertEqual(resolve_canonical_place("Vizag"), "Visakhapatnam")
        self.assertEqual(resolve_canonical_place("Lammasingi"), "Lambasingi")
        self.assertEqual(resolve_canonical_place("Gandicota"), "Gandikota")
        self.assertEqual(resolve_canonical_place("Sreesailam"), "Srisailam")

        araku_hits = search_locations("Ara", limit=6)
        self.assertTrue(any("Araku" in h["name"] for h in araku_hits))

        client = triptics_app.app.test_client()
        # Removed Trip Rescue standalone UI redirects cleanly to Trip Diary while Guest Export stays safe
        r_page = client.get("/trip-rescue")
        self.assertEqual(r_page.status_code, 302)

        exp_resp = client.get("/api/trip-rescue/export?session_id=guest_isolated")
        self.assertEqual(exp_resp.status_code, 200)
        exp_data = exp_resp.get_json()
        self.assertTrue(exp_data["success"])
        self.assertIn("disclaimer", exp_data["itinerary_export"])
        self.assertNotIn("email", json.dumps(exp_data).lower())
        self.assertNotIn("password", json.dumps(exp_data).lower())

    def test_telugu_voice_command_and_invalid_tool_rejection(self):
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as mf:
            mem_path = mf.name
        try:
            te_turn = orchestrate_voice_turn(
                "విశాఖపట్నం నుండి అరకు 3 రోజులు 15000 బడ్జెట్ ట్రిప్",
                language="te-IN",
                session_id="te_demo",
                memory_path=mem_path,
            )
            self.assertTrue(te_turn["success"])
            self.assertEqual(te_turn["language"], "te-IN")
            self.assertIsNotNone(te_turn.get("active_plan"))

            bad_tool = execute_registered_tool("exec_shell", {"cmd": "dir"}, session_id="te_demo", memory_path=mem_path)
            self.assertFalse(bad_tool["success"])
        finally:
            if os.path.exists(mem_path):
                os.remove(mem_path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
