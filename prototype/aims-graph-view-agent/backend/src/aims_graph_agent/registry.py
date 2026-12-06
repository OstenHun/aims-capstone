"""Thread-safe in-memory cancellation registry for the single-process PoC."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event, Lock


@dataclass(slots=True)
class _RunControl:
    cancellation_requested: Event = field(default_factory=Event)


class RunRegistry:
    """Tracks active run cancellation signals.

    This is deliberately process-local.  A production multi-worker deployment
    needs a shared store or message bus and a retention policy for terminal runs.
    """

    def __init__(self) -> None:
        self._controls: dict[str, _RunControl] = {}
        self._lock = Lock()

    def register(self, run_id: str) -> bool:
        with self._lock:
            if run_id in self._controls:
                return False
            self._controls[run_id] = _RunControl()
            return True

    def finish(self, run_id: str) -> None:
        with self._lock:
            self._controls.pop(run_id, None)

    def request_cancel(self, run_id: str) -> bool:
        with self._lock:
            control = self._controls.get(run_id)
            if control is None:
                return False
            control.cancellation_requested.set()
            return True

    def is_cancelled(self, run_id: str) -> bool:
        with self._lock:
            control = self._controls.get(run_id)
            return control is not None and control.cancellation_requested.is_set()

    def active_count(self) -> int:
        with self._lock:
            return len(self._controls)
