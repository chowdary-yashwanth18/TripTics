# ============================================================
# utils/agents/budget_guardian.py  -  Intelligent Budget Guardian
# ============================================================
"""Detects budget overruns, recalculates expenses live, and finds under-budget alternatives."""

import math
from utils.agents.base import AgentResult, BaseTravelAgent, canonical_place_name, select_fast_candidate_df
from utils.budget_engine import calculate_comprehensive_budget
from utils.currency import convert_currency
from utils.data_loader import load_destinations
from utils.recommender import recommend_destinations
from utils.state_info import STATE_INFO


class BudgetGuardianAgent(BaseTravelAgent):
    """Monitors trip budgets, spots overruns, and optimizes costs or finds cheaper destinations."""

    agent_name = "BudgetGuardianAgent"

    def run(self, context):
        days = max(1, min(30, int(context.get("days") or 3)))
        travelers = max(1, min(100, int(context.get("travelers") or 2)))
        budget = max(500, int(context.get("budget") or 15000))
        currency = (context.get("currency") or "INR").upper()
        starting_city = (context.get("starting_city") or context.get("home_city") or "Hyderabad").strip()
        destination = (context.get("destination") or "all").strip()
        top_pick = context.get("top_pick")
        accom_data = context.get("accom_data")

        if currency != "INR":
            conv = convert_currency(budget, from_currency=currency, to_currency="INR")
            budget_inr = int(conv.get("converted_amount", budget) if isinstance(conv, dict) else conv)
        else:
            budget_inr = budget

        # Fast path when evaluating stays directly without full itinerary regeneration
        if accom_data and not top_pick:
            stays = accom_data.get("recommended_stays") or []
            best_price = int(float(stays[0].get("price") or 1800)) if stays else 1800
            nights = max(1, days - 1)
            rooms = math.ceil(travelers / 2.0)
            est_stay_total = best_price * nights * rooms
            report = calculate_comprehensive_budget(
                days=days,
                travelers=travelers,
                user_budget=budget_inr,
                avg_hotel_per_day=max(600, best_price),
                avg_food_per_day_per_person=500,
                avg_local_travel_per_day=400,
                avg_shopping_per_person=300,
            )
            est_trip_total = report.get("total_cost", est_stay_total)
            diff = budget_inr - est_trip_total
            is_over = diff < 0
            loc_name = canonical_place_name(accom_data.get("location") or destination)
            summary = (
                f"### 🛡️ Stay Budget Audit ({loc_name})\n"
                f"* **Estimated Stay Subtotal:** ₹{est_stay_total:,} ({nights} night{'s' if nights > 1 else ''}, {rooms} room{'s' if rooms > 1 else ''})\n"
                f"* **Estimated Trip Total (with meals & local travel):** ₹{est_trip_total:,} vs ₹{budget_inr:,} target."
            )
            return AgentResult(
                agent_name=self.agent_name,
                success=True,
                summary=summary,
                speech_summary=f"At {loc_name}, your stay estimate is rupees {est_stay_total:,} and total trip estimate is around rupees {est_trip_total:,}.",
                data={
                    "budget_inr": budget_inr,
                    "estimated_total": est_trip_total,
                    "remaining_inr": diff,
                    "is_over_budget": is_over,
                    "report": report,
                    "under_budget_alternatives": [],
                },
                tasks=[{"agent": self.agent_name, "step": f"Audited stay affordability in {loc_name}", "status": "done"}],
            )

        df = load_destinations()
        if not top_pick:
            rec_data = recommend_destinations(
                df,
                budget=budget_inr,
                days=days,
                travelers=travelers,
                trip_type=(context.get("travel_style") or "all"),
                target_state=destination,
                starting_city=starting_city,
            )
            matches = rec_data.get("matches", [])
            alts = rec_data.get("alternatives", [])
            top_pick = (matches or alts or [None])[0]
        else:
            matches = [top_pick] if top_pick.get("Total_Cost", 0) <= budget_inr else []
            alts = []

        if not top_pick:
            return AgentResult(
                agent_name=self.agent_name,
                success=False,
                summary=f"Could not evaluate budget for '{destination}'.",
                tasks=[{"agent": self.agent_name, "step": "Check trip cost", "status": "failed"}],
            )

        # Recalculate explicit budget report using TripTics's budget engine
        nights = max(0, days - 1)
        rooms = math.ceil(travelers / 2.0)
        avg_hotel_night = int(top_pick.get("Hotel_Cost", 0) / max(1, nights * rooms)) if nights else 1500
        avg_food_day = int(top_pick.get("Food_Cost", 600) / max(1, days * travelers))
        avg_local_day = int(top_pick.get("Local_Transport", 400) / max(1, days))
        outbound = (top_pick.get("Outbound_Options") or [None])[0]
        ret = (top_pick.get("Return_Options") or [None])[0]

        report = calculate_comprehensive_budget(
            days=days,
            travelers=travelers,
            user_budget=budget_inr,
            avg_hotel_per_day=max(600, avg_hotel_night),
            avg_food_per_day_per_person=max(300, avg_food_day),
            avg_local_travel_per_day=max(200, avg_local_day),
            avg_shopping_per_person=max(300, int(top_pick.get("Shopping_Cost", 500) / travelers)),
            outbound_option=outbound,
            return_option=ret,
        )

        total_cost = top_pick.get("Total_Cost", report.get("total_cost", 0))
        diff = budget_inr - total_cost
        is_over = diff < 0

        # If over budget, proactively fetch best under-budget destinations fast
        cheaper_picks = []
        if is_over:
            sub_df = select_fast_candidate_df(df, "all", budget_inr, days, travelers, max_rows=8)
            all_rec = recommend_destinations(
                sub_df,
                budget=budget_inr,
                days=days,
                travelers=travelers,
                trip_type="all",
                target_state="all",
                starting_city=starting_city,
            )
            cheaper_picks = all_rec.get("matches", [])[:3]

        disp_dest = canonical_place_name(top_pick["Destination"])
        req_low = destination.lower()
        top_state = str(top_pick.get("State", "")).strip()
        if req_low not in ("all", "anywhere", "") and (
            any(req_low == s.lower() for s in STATE_INFO.keys()) or req_low == top_state.lower()
        ) and req_low != disp_dest.lower():
            disp_dest = top_state or canonical_place_name(destination).title()
        lines = [f"### 🛡️ Budget Guardian Analysis (Target: ₹{budget_inr:,})"]
        if is_over:
            lines.append(
                f"* **⚠️ Budget Overrun Alert:** **{disp_dest}** costs **₹{total_cost:,}** "
                f"(exceeds ₹{budget_inr:,} by **₹{abs(diff):,}**)."
            )
            max_nightly = max(600, int((budget_inr - top_pick.get("Travel_Cost", 0) - top_pick.get("Food_Cost", 0)) / max(1, nights * rooms)))
            lines.append(f"* **Optimization Lever:** Switch to budget stays under **₹{max_nightly:,}/night**, train/bus transit, or trim duration to {max(1, days - 1)} days.")
            if cheaper_picks:
                alt_txt = ", ".join(f"**{canonical_place_name(p['Destination'])}** (₹{p['Total_Cost']:,})" for p in cheaper_picks)
                lines.append(f"* **Under-Budget Alternatives Found:** {alt_txt}")
        else:
            lines.append(
                f"* **✅ Budget Safe:** **{disp_dest}** fits cleanly at **₹{total_cost:,}** "
                f"(**₹{diff:,} remaining**, {report.get('utilization_pct', 0)}% utilization)."
            )
        lines.append(
            f"* **Recommended Contingency Reserve (10%):** ₹{report.get('emergency_reserve', int(total_cost * 0.1)):,}"
        )

        speech = (
            f"Budget Guardian checked your {days}-day {disp_dest} plan against rupees {budget_inr:,}. "
            + (
                f"It is over budget by rupees {abs(diff):,}. "
                + (f"Top under-budget alternative is {cheaper_picks[0]['Destination']} at rupees {cheaper_picks[0]['Total_Cost']:,}." if cheaper_picks else "Switching to budget stays or fewer days will make it fit.")
                if is_over
                else f"You are within budget with rupees {diff:,} remaining."
            )
        )

        return AgentResult(
            agent_name=self.agent_name,
            success=True,
            summary="\n".join(lines),
            speech_summary=speech,
            data={
                "budget_inr": budget_inr,
                "estimated_total": total_cost,
                "remaining_inr": diff,
                "is_over_budget": is_over,
                "budget_report": report,
                "under_budget_alternatives": cheaper_picks,
            },
            tasks=[
                {"agent": self.agent_name, "step": f"Audited ₹{budget_inr:,} budget vs ₹{total_cost:,} estimated total", "status": "done"},
                {"agent": self.agent_name, "step": "Found under-budget alternatives" if cheaper_picks else "Verified 10% emergency buffer", "status": "done"},
            ],
        )
