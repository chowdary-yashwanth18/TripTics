# ============================================================
# utils/travel_memory.py  -  Persistent Travel Memory Store
# ============================================================
"""
Isolated JSON persistence for TripTics 2.0 Voice Companion:
- Stores user preferences (home city, preferred style, language, currency)
- Tracks the active trip plan state for multi-turn autonomous edits
  (e.g., 'Reduce the budget to ₹15,000')
- Archives unfinished / saved plans so users can resume later
- Stores conversation history independently of data/trip_diary.json
"""

from datetime import datetime, timezone
import json
import os
import threading
import time
import uuid


DEFAULT_MEMORY_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "agent_memory.json",
)
_LOCK = threading.Lock()
_MAX_HISTORY = 40
_MAX_SAVED_PLANS = 10


def _now_iso():
    """Returns current UTC ISO timestamp string."""
    return datetime.now(timezone.utc).isoformat()


def _default_session():
    """Builds a fresh session memory structure."""
    return {
        "preferences": {
            "home_city": "",
            "preferred_currency": "INR",
            "preferred_language": "en-IN",
            "travel_style": "",
            "default_travelers": 2,
        },
        "active_plan": None,
        "ride_state": None,
        "saved_plans": [],
        "history": [],
        "pending_confirmation": None,
        "pending_question": None,
        "last_action_fingerprint": "",
        "mode": "voice",
        "updated_at": _now_iso(),
    }


def _read_store(memory_path=None):
    path = memory_path or DEFAULT_MEMORY_PATH
    if not os.path.exists(path):
        return {"sessions": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("sessions"), dict):
            return data
    except Exception:
        pass
    return {"sessions": {}}


def _write_store(store, memory_path=None):
    path = memory_path or DEFAULT_MEMORY_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=2, ensure_ascii=False)
    for attempt in range(6):
        try:
            os.replace(tmp_path, path)
            return
        except PermissionError:
            if attempt < 5:
                time.sleep(0.05)
    # Fallback if OneDrive/antivirus temporarily locks rename
    with open(path, "w", encoding="utf-8") as f:
        json.dump(store, f, indent=2, ensure_ascii=False)
    try:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    except OSError:
        pass


def _ensure_session(store, session_id="default"):
    sid = str(session_id or "default").strip() or "default"
    if sid not in store["sessions"] or not isinstance(store["sessions"][sid], dict):
        store["sessions"][sid] = _default_session()
    sess = store["sessions"][sid]
    base = _default_session()
    for key, val in base.items():
        if key not in sess:
            sess[key] = val
    for pkey, pval in base["preferences"].items():
        sess["preferences"].setdefault(pkey, pval)
    return sid, sess


def load_memory(session_id="default", memory_path=None):
    """Loads the memory dictionary for the given session."""
    with _LOCK:
        store = _read_store(memory_path)
        _, sess = _ensure_session(store, session_id)
        return json.loads(json.dumps(sess))


def update_preferences(prefs_dict, session_id="default", memory_path=None):
    """Merges non-empty user travel preferences into persistent memory."""
    if not isinstance(prefs_dict, dict):
        return load_memory(session_id, memory_path)["preferences"]
    with _LOCK:
        store = _read_store(memory_path)
        _, sess = _ensure_session(store, session_id)
        for key, val in prefs_dict.items():
            if key in sess["preferences"] and val not in (None, ""):
                if key == "home_city":
                    low_v = str(val).strip().lower()
                    if len(low_v.split()) > 3 or any(bad in low_v.split() for bad in ("hi", "hello", "i", "want", "to", "from")):
                        continue
                sess["preferences"][key] = val
        sess["updated_at"] = _now_iso()
        _write_store(store, memory_path)
        return dict(sess["preferences"])


def get_active_plan(session_id="default", memory_path=None):
    """Returns the currently active trip plan snapshot or None."""
    return load_memory(session_id, memory_path).get("active_plan")


def save_active_plan(plan_dict, archive_existing=False, session_id="default", memory_path=None):
    """Stores/updates the active trip plan and keeps saved unfinished drafts synced."""
    if not isinstance(plan_dict, dict):
        return None
    with _LOCK:
        store = _read_store(memory_path)
        _, sess = _ensure_session(store, session_id)
        prev = sess.get("active_plan")
        if archive_existing and isinstance(prev, dict) and prev.get("destination"):
            _upsert_saved_plan(sess, prev)

        plan_copy = json.loads(json.dumps(plan_dict))
        if not plan_copy.get("plan_id"):
            if archive_existing:
                plan_copy["plan_id"] = str(uuid.uuid4())[:8]
            else:
                plan_copy["plan_id"] = (prev or {}).get("plan_id") or str(uuid.uuid4())[:8]
        plan_copy.setdefault("status", "in_progress")
        plan_copy["updated_at"] = _now_iso()

        sess["active_plan"] = plan_copy
        if plan_copy.get("destination") or plan_copy.get("budget"):
            _upsert_saved_plan(sess, plan_copy)
        sess["updated_at"] = _now_iso()
        _write_store(store, memory_path)
        return plan_copy


def _upsert_saved_plan(sess, plan):
    pid = plan.get("plan_id")
    saved = [p for p in sess.get("saved_plans", []) if p.get("plan_id") != pid]
    saved.insert(0, json.loads(json.dumps(plan)))
    sess["saved_plans"] = saved[:_MAX_SAVED_PLANS]


def list_saved_plans(session_id="default", memory_path=None):
    """Returns saved/unfinished plans sorted newest first."""
    return load_memory(session_id, memory_path).get("saved_plans", [])


def resume_saved_plan(plan_id=None, session_id="default", memory_path=None):
    """Restores a saved plan (or most recent unfinished plan) as the active plan."""
    with _LOCK:
        store = _read_store(memory_path)
        _, sess = _ensure_session(store, session_id)
        saved = sess.get("saved_plans", [])
        target = None
        if plan_id:
            target = next((p for p in saved if p.get("plan_id") == plan_id), None)
        elif saved:
            target = saved[0]
        if not target:
            return None
        restored = json.loads(json.dumps(target))
        restored["updated_at"] = _now_iso()
        sess["active_plan"] = restored
        sess["updated_at"] = _now_iso()
        _write_store(store, memory_path)
        return restored


def append_turn(role, text, lang="en-IN", agents_used=None, tasks=None, cards=None, session_id="default", memory_path=None):
    """Appends a single conversation turn into persistent session history."""
    with _LOCK:
        store = _read_store(memory_path)
        _, sess = _ensure_session(store, session_id)
        entry = {
            "role": "user" if role == "user" else "assistant",
            "text": str(text or "").strip(),
            "lang": lang or "en-IN",
            "agents_used": list(agents_used or []),
            "tasks": list(tasks or []),
            "cards": json.loads(json.dumps(list(cards or [])[:5])),
            "timestamp": _now_iso(),
        }
        sess["history"].append(entry)
        sess["history"] = sess["history"][-_MAX_HISTORY:]
        sess["updated_at"] = _now_iso()
        _write_store(store, memory_path)
        return entry


def reset_session(session_id="default", keep_preferences=True, memory_path=None):
    """Clears active plan and chat history while optionally retaining saved preferences & drafts."""
    with _LOCK:
        store = _read_store(memory_path)
        _, sess = _ensure_session(store, session_id)
        prefs = dict(sess.get("preferences", {})) if keep_preferences else _default_session()["preferences"]
        saved = list(sess.get("saved_plans", [])) if keep_preferences else []
        fresh = _default_session()
        fresh["preferences"] = prefs
        fresh["saved_plans"] = saved
        store["sessions"][str(session_id or "default")] = fresh
        _write_store(store, memory_path)
        return fresh


def set_session_fields(fields_dict, session_id="default", memory_path=None):
    """Updates top-level concierge state fields (e.g. pending_confirmation, mode, ride_state)."""
    if not isinstance(fields_dict, dict):
        return load_memory(session_id, memory_path)
    allowed = {"pending_confirmation", "pending_question", "last_action_fingerprint", "mode", "ride_state"}
    with _LOCK:
        store = _read_store(memory_path)
        _, sess = _ensure_session(store, session_id)
        for k, v in fields_dict.items():
            if k in allowed:
                sess[k] = v
        sess["updated_at"] = _now_iso()
        _write_store(store, memory_path)
        return json.loads(json.dumps(sess))


def update_ride_state(updates, replace=False, session_id="default", memory_path=None):
    """Atomically merges or replaces structured ride-booking state across turns."""
    with _LOCK:
        store = _read_store(memory_path)
        _, sess = _ensure_session(store, session_id)
        base = {} if replace or not isinstance(sess.get("ride_state"), dict) else dict(sess["ride_state"])
        if isinstance(updates, dict):
            for k, v in updates.items():
                if v is not None and v != "":
                    base[k] = v
                elif replace:
                    base[k] = v
        sess["ride_state"] = base
        sess["updated_at"] = _now_iso()
        _write_store(store, memory_path)
        return json.loads(json.dumps(base))
