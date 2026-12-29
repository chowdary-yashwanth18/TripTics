# services/task_executor.py
"""
Non-Blocking Session-Scoped Task Executor & Progress State Machine.
Tracks autonomous voice tasks through explicit states:
IDLE -> LISTENING -> PROCESSING -> UNDERSTANDING -> EXECUTING ->
WAITING_FOR_CONFIRMATION -> SPEAKING -> COMPLETED / ERROR / CANCELLED.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional


VALID_VOICE_STATES = {
    "IDLE",
    "LISTENING",
    "PROCESSING",
    "UNDERSTANDING",
    "EXECUTING",
    "WAITING_FOR_CONFIRMATION",
    "SPEAKING",
    "COMPLETED",
    "ERROR",
    "CANCELLED",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class TaskRecord:
    task_id: str
    session_id: str
    intent: str
    state: str = "PROCESSING"
    progress_message: str = "Starting task..."
    steps: List[Dict[str, str]] = field(default_factory=list)
    result: Optional[Dict[str, Any]] = None
    requires_confirmation: bool = False
    confirmation_prompt: str = ""
    confirmation_payload: Optional[Dict[str, Any]] = None
    error: str = ""
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class TaskExecutorService:
    """Thread-safe task coordinator preventing Flask request blocking and protecting session isolation."""

    def __init__(self, max_workers: int = 4):
        self._lock = threading.Lock()
        self._tasks: Dict[str, TaskRecord] = {}
        self._pool = ThreadPoolExecutor(max_workers=max_workers)

    def create_task(self, session_id: str, intent: str, initial_message: str = "Understanding your request...") -> TaskRecord:
        tid = str(uuid.uuid4())[:10]
        rec = TaskRecord(
            task_id=tid,
            session_id=str(session_id or "default"),
            intent=str(intent or "general"),
            state="UNDERSTANDING",
            progress_message=initial_message,
            steps=[{"state": "UNDERSTANDING", "message": initial_message, "at": _now_iso()}],
        )
        with self._lock:
            self._tasks[tid] = rec
            if len(self._tasks) > 200:
                oldest = next(iter(self._tasks))
                self._tasks.pop(oldest, None)
        return rec

    def update_state(self, task_id: str, state: str, progress_message: str = "") -> Optional[TaskRecord]:
        norm = str(state or "PROCESSING").upper()
        if norm not in VALID_VOICE_STATES:
            norm = "PROCESSING"
        with self._lock:
            rec = self._tasks.get(task_id)
            if not rec or rec.state == "CANCELLED":
                return rec
            rec.state = norm
            if progress_message:
                rec.progress_message = progress_message
                rec.steps.append({"state": norm, "message": progress_message, "at": _now_iso()})
            rec.updated_at = _now_iso()
            return rec

    def submit_background(
        self,
        session_id: str,
        intent: str,
        worker_fn: Callable[[Callable[[str, str], None]], Dict[str, Any]],
        initial_message: str = "Processing request...",
    ) -> TaskRecord:
        rec = self.create_task(session_id, intent, initial_message=initial_message)
        tid = rec.task_id

        def _runner():
            try:
                def _progress(st: str, msg: str):
                    self.update_state(tid, st, msg)

                res = worker_fn(_progress)
                with self._lock:
                    cur = self._tasks.get(tid)
                    if not cur or cur.state == "CANCELLED":
                        return
                    cur.result = res
                    if isinstance(res, dict) and res.get("requires_confirmation"):
                        cur.state = "WAITING_FOR_CONFIRMATION"
                        cur.requires_confirmation = True
                        cur.confirmation_prompt = res.get("confirmation_prompt") or "Please confirm before proceeding."
                        cur.confirmation_payload = res.get("confirmation_payload")
                        cur.progress_message = cur.confirmation_prompt
                    else:
                        cur.state = "COMPLETED"
                        cur.progress_message = (res or {}).get("message") or "Results ready."
                    cur.steps.append({"state": cur.state, "message": cur.progress_message, "at": _now_iso()})
                    cur.updated_at = _now_iso()
            except Exception as exc:
                with self._lock:
                    cur = self._tasks.get(tid)
                    if cur and cur.state != "CANCELLED":
                        cur.state = "ERROR"
                        cur.error = str(exc)
                        cur.progress_message = f"Task failed: {exc}"
                        cur.updated_at = _now_iso()

        self._pool.submit(_runner)
        return rec

    def get_task(self, task_id: str, session_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            rec = self._tasks.get(task_id)
            if not rec:
                return None
            if session_id is not None and rec.session_id != str(session_id):
                return None
            return rec.to_dict()

    def request_confirmation(self, task_id: str, session_id: str, prompt: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        with self._lock:
            rec = self._tasks.get(task_id)
            if not rec or rec.session_id != str(session_id):
                return None
            rec.state = "WAITING_FOR_CONFIRMATION"
            rec.requires_confirmation = True
            rec.confirmation_prompt = prompt
            rec.confirmation_payload = payload
            rec.progress_message = prompt
            rec.steps.append({"state": "WAITING_FOR_CONFIRMATION", "message": prompt, "at": _now_iso()})
            rec.updated_at = _now_iso()
            return rec.to_dict()

    def confirm_task(self, task_id: str, session_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            rec = self._tasks.get(task_id)
            if not rec or rec.session_id != str(session_id):
                return None
            rec.requires_confirmation = False
            rec.state = "COMPLETED"
            rec.progress_message = "Action confirmed by user."
            rec.steps.append({"state": "COMPLETED", "message": rec.progress_message, "at": _now_iso()})
            rec.updated_at = _now_iso()
            return rec.to_dict()

    def cancel_task(self, task_id: str, session_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            rec = self._tasks.get(task_id)
            if not rec or rec.session_id != str(session_id):
                return None
            rec.requires_confirmation = False
            rec.state = "CANCELLED"
            rec.progress_message = "Task cancelled by user."
            rec.steps.append({"state": "CANCELLED", "message": rec.progress_message, "at": _now_iso()})
            rec.updated_at = _now_iso()
            return rec.to_dict()


DEFAULT_TASK_EXECUTOR = TaskExecutorService()
