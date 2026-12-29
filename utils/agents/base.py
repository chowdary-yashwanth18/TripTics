# ============================================================
# utils/agents/base.py  -  Shared Agent Contracts & Speech Helpers
# ============================================================
"""
Defines normalized agent outputs, task execution trace steps,
multilingual helpers (English, Telugu, Hindi), and speech text formatting
so every specialised agent shares a predictable, crash-safe interface.
"""

from dataclasses import dataclass, field
import math
import re


def canonical_place_name(name):
    """Strips synthetic universal-generator prefixes so towns/areas keep their true name."""
    text = str(name or "").strip()
    for prefix in ("Downtown ", "Scenic Outskirts of ", "Historic District of "):
        if text.lower().startswith(prefix.lower()):
            return text[len(prefix):].strip()
    return text


def select_fast_candidate_df(df, destination, budget, days, travelers, travel_style="all", max_rows=6):
    """Pre-filters large destination CSVs when target_state='all' so voice agents respond in ~1-2s."""
    dest_low = str(destination or "all").strip().lower()
    if dest_low not in ("all", "anywhere", "anywhere in the world", ""):
        return df
    rooms = math.ceil(max(1, travelers) / 2.0)
    nights = max(0, max(1, days) - 1)
    sub = df.copy()
    if travel_style and str(travel_style).lower() != "all" and "Type" in sub.columns:
        typed = sub[sub["Type"].str.lower().str.contains(str(travel_style).lower(), na=False)]
        if not typed.empty:
            sub = typed
    est_col = (
        sub["Avg_Hotel_Per_Day"].fillna(2000) * nights * rooms
        + sub["Avg_Food_Per_Day_Per_Person"].fillna(600) * max(1, days) * max(1, travelers)
        + sub["Avg_Local_Travel_Per_Day"].fillna(400) * max(1, days)
    )
    sub = sub.assign(_est=est_col, _gap=(est_col - max(500, budget) * 0.72).abs())
    try:
        from utils.geography import CITY_COORDINATES
        known_mask = sub["Destination"].astype(str).str.lower().str.strip().isin(CITY_COORDINATES)
        if int(known_mask.sum()) >= max_rows:
            sub_known = sub[known_mask]
            within_known = sub_known[sub_known["_est"] <= max(500, budget)]
            if len(within_known) >= 1:
                return within_known.sort_values("_gap").head(max_rows).drop(columns=["_est", "_gap"])
    except Exception:
        pass
    within = sub[sub["_est"] <= max(500, budget)]
    ranked = within.sort_values("_gap") if not within.empty else sub.sort_values("_est")
    return ranked.head(max_rows).drop(columns=["_est", "_gap"])


SUPPORTED_LANGUAGES = {
    "en-IN": {"code": "en-IN", "name": "English", "short": "EN"},
    "te-IN": {"code": "te-IN", "name": "తెలుగు (Telugu)", "short": "TE"},
    "hi-IN": {"code": "hi-IN", "name": "हिन्दी (Hindi)", "short": "HI"},
}


def normalize_lang(lang_value):
    """Normalizes flexible language codes/names into en-IN, te-IN, or hi-IN."""
    val = str(lang_value or "en-IN").strip().lower()
    if val in ("te", "te-in", "telugu") or "తెలుగు" in val:
        return "te-IN"
    if val in ("hi", "hi-in", "hindi") or "हिन्दी" in val or "हिंदी" in val:
        return "hi-IN"
    return "en-IN"


def strip_markdown_for_speech(text, max_chars=420):
    """Converts Markdown chat responses into crisp spoken sentences for Web Speech TTS."""
    if not text:
        return ""
    cleaned = str(text)
    cleaned = re.sub(r"```[\s\S]*?```", " ", cleaned)
    cleaned = re.sub(r"^#{1,6}\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = cleaned.replace("**", "").replace("__", "").replace("`", "")
    cleaned = re.sub(r"^\s*[-*•]\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"[^\w\s₹$.,!?:;/%()\-\u0900-\u097F\u0C00-\u0C7F]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = cleaned.replace("₹", "rupees ")
    if len(cleaned) > max_chars:
        cut = cleaned[:max_chars]
        last_stop = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
        if last_stop > 80:
            cleaned = cut[: last_stop + 1]
        else:
            cleaned = cut.rsplit(" ", 1)[0].rstrip(",;:") + "."
    return cleaned


@dataclass
class AgentResult:
    """Standardized return object from any specialised TripTics agent."""

    agent_name: str
    success: bool
    summary: str
    speech_summary: str = ""
    data: dict = field(default_factory=dict)
    tasks: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    cards: list = field(default_factory=list)

    def to_dict(self):
        return {
            "agent_name": self.agent_name,
            "success": self.success,
            "summary": self.summary,
            "speech_summary": self.speech_summary or strip_markdown_for_speech(self.summary),
            "data": self.data,
            "tasks": self.tasks,
            "warnings": self.warnings,
            "cards": self.cards,
        }


class BaseTravelAgent:
    """Base class wrapping existing TripTics functions safely with trace steps."""

    agent_name = "BaseAgent"

    def run(self, context):
        raise NotImplementedError

    def safe_run(self, context):
        try:
            return self.run(context)
        except Exception as exc:
            return AgentResult(
                agent_name=self.agent_name,
                success=False,
                summary=f"{self.agent_name} encountered an issue: {exc}",
                speech_summary=f"{self.agent_name} could not complete that step.",
                tasks=[{"agent": self.agent_name, "step": "Execute tool", "status": "failed"}],
                warnings=[str(exc)],
            )
