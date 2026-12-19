"""Progress events and latency for one tutoring turn.

Each layer calls `emit` to say what it did. Nothing happens unless a request is listening (`collect`).
Events are shown to the student: never put the stored answer, a hidden result or a prompt in them.

Latency: every step carries `ms`, the milliseconds from the start of the turn to that step. Each outbound
HTTP call made during the turn (model APIs, the Qwen host, the NCERT embedder) is reported by request_log
through `call`, and `latency()` sums it all up for the reply:

    {"total_ms": 2140, "external_ms": 1710, "calls": [{"service": "Qwen", "ms": 1650, "status": 200}, ...]}
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import logging
import time
from typing import Callable

log = logging.getLogger(__name__)


@dataclass
class _Turn:
    sink: Callable[[dict], None]
    start: float = field(default_factory=time.perf_counter)
    calls: list[dict] = field(default_factory=list)

    def ms(self) -> int:
        return round((time.perf_counter() - self.start) * 1000)


_turn: ContextVar[_Turn | None] = ContextVar("trace_turn", default=None)


def emit(stage: str, title: str, detail: str = "", data: dict | None = None) -> None:
    """`data` is optional structured detail (plain JSON values) for clients and logs, e.g. the scores behind a
    decision; it is sent and saved with the step (null when there is none, so every step has the same shape)."""
    turn = _turn.get()
    if turn is None:
        return
    try:
        turn.sink({"stage": stage, "title": title, "detail": detail, "data": data, "ms": turn.ms()})
    except Exception as error:                     # a broken listener must never break the turn
        log.warning("Trace event dropped (%s)", type(error).__name__)


def call(service: str, ms: int, status) -> None:
    """Record one outbound HTTP call made during the current turn (no-op outside a turn)."""
    turn = _turn.get()
    if turn is not None:
        turn.calls.append({"service": service, "ms": ms, "status": status})


def latency() -> dict | None:
    """Where the current turn's time went so far: total, time waiting on outside services, and each call."""
    turn = _turn.get()
    if turn is None:
        return None
    total = turn.ms()
    return {"total_ms": total, "external_ms": min(total, sum(c["ms"] for c in turn.calls)),
            "calls": list(turn.calls)}


@contextmanager
def collect(sink: Callable[[dict], None]):
    token = _turn.set(_Turn(sink))
    try:
        yield
    finally:
        _turn.reset(token)
