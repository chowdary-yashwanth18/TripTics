# ============================================================
# utils/agents/analytics_currency_agent.py  -  Analytics & Currency
# ============================================================
"""Wraps TripTics travel analytics KPIs/insights and live ISO 4217 currency conversion."""

from utils.agents.base import AgentResult, BaseTravelAgent
from utils.analytics import get_key_insights, get_kpi_metrics
from utils.currency import CURRENCY_REGISTRY, convert_currency, get_all_exchange_rates
from utils.data_loader import load_destinations


class AnalyticsCurrencyAgent(BaseTravelAgent):
    """Surfaces dataset analytics insights and verified currency conversion rates."""

    agent_name = "AnalyticsCurrencyAgent"

    def run(self, context):
        mode = context.get("analytics_mode") or "analytics"
        amount = float(context.get("convert_amount") or context.get("budget") or 20000)
        from_cur = (context.get("from_currency") or "INR").upper()
        to_cur = (context.get("to_currency") or "USD").upper()

        if mode == "currency":
            conv_res = convert_currency(amount, from_currency=from_cur, to_currency=to_cur)
            converted = float(conv_res.get("converted_amount", 0) if isinstance(conv_res, dict) else conv_res)
            sym = conv_res.get("symbol") if isinstance(conv_res, dict) else CURRENCY_REGISTRY.get(to_cur, {}).get("symbol", to_cur)
            ts = conv_res.get("timestamp", "") if isinstance(conv_res, dict) else ""
            is_live = bool(conv_res.get("is_live", False)) if isinstance(conv_res, dict) else False
            src_label = "live ECB/FX feed" if is_live else "verified benchmark FX table"
            summary = (
                f"**{amount:,.0f} {from_cur}** equals **{sym}{converted:,.2f} {to_cur}** "
                f"(using {src_label}, updated {ts})."
            )
            return AgentResult(
                agent_name=self.agent_name,
                success=True,
                summary=summary,
                speech_summary=f"{amount:,.0f} {from_cur} is approximately {converted:,.2f} {to_cur}.",
                data={"amount": amount, "from": from_cur, "to": to_cur, "converted": converted, "is_live": is_live},
                tasks=[{"agent": self.agent_name, "step": f"Converted {from_cur} to {to_cur}", "status": "done"}],
                cards=[
                    {
                        "type": "analytics",
                        "title": "Currency Conversion",
                        "subtitle": src_label,
                        "metrics": [
                            {"label": from_cur, "value": f"{amount:,.0f}"},
                            {"label": to_cur, "value": f"{sym}{converted:,.2f}"},
                        ],
                    }
                ],
            )

        df = load_destinations()
        kpis = get_kpi_metrics(df)
        insights = get_key_insights(df)
        top_insights = insights[:3]
        lines = [
            f"Across **{kpis['total_destinations']} TripTics destinations**, average hotel cost is **₹{kpis['avg_hotel']}/night**, "
            f"with **{kpis['best_type']}** offering the best daily value (from ₹{kpis['cheapest_daily']}/day)."
        ]
        for ins in top_insights:
            lines.append(f"* **{ins['title']}:** {ins['text']}")

        return AgentResult(
            agent_name=self.agent_name,
            success=True,
            summary="\n".join(lines),
            speech_summary=f"Across {kpis['total_destinations']} destinations, {kpis['best_type']} trips offer the lowest daily cost starting around rupees {kpis['cheapest_daily']}.",
            data={"kpis": kpis, "insights": top_insights},
            tasks=[{"agent": self.agent_name, "step": "Computed TripTics dataset KPIs & insights", "status": "done"}],
            cards=[
                {
                    "type": "analytics",
                    "title": "TripTics Travel Analytics",
                    "subtitle": f"{kpis['total_destinations']} Curated Destinations",
                    "metrics": [
                        {"label": "Lowest Daily Cost", "value": f"₹{kpis['cheapest_daily']}"},
                        {"label": "Avg Stay / Night", "value": f"₹{kpis['avg_hotel']}"},
                        {"label": "Best Value Category", "value": str(kpis["best_type"])},
                    ],
                    "action_url": "/dashboard",
                    "action_label": "Open Full Dashboard",
                }
            ],
        )
