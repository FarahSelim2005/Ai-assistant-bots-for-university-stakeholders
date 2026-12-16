"""Fair use of the shared model API keys: limits per university and per visitor.

Every university's chat uses the same model API keys, so one university's heavy traffic must
not slow down the others. Each chat request (a question, a voice question, a file, a CV; not
page loads or admin pages) goes through `chat_turn`:

1. Per visitor: at most config.VISITOR_REQUESTS_PER_MINUTE from one IP address within one
   university in any 60 seconds, so one visitor or bot cannot use up the university's limit.
2. Per university: at most its plan's requests_per_minute in any 60 seconds (migration 014).
3. Per university: at most its plan's parallel_requests answered at the same time; one more
   waits up to config.CHAT_SLOT_WAIT_SECONDS for a free slot.
Over a limit: HTTP 429 with Retry-After and BUSY, before any model call. A request turned away
by 1 or 2 is not counted.

The counters live in this process's memory: the backend runs one Uvicorn process (see the
Dockerfile). With several processes or servers they would have to move to a shared store.
"""
import asyncio
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app import config, tenants
from app.db import get_connection

BUSY = "Many questions right now, please try again in a few seconds."
WINDOW_SECONDS = 60.0
DEFAULT_LIMITS = (60, 4)  # (requests per minute, at the same time) of a plan that cannot be read
PLAN_CACHE_SECONDS = 60
SLOT_POLL_SECONDS = 0.05
SLOT_RETRY_AFTER = 5  # seconds, when no slot became free in time
MAX_VISITORS = 50_000  # visitor windows kept before the empty ones are cleared

clock = time.monotonic  # replaced in tests to jump a minute ahead

_lock = threading.Lock()
_universities: dict[uuid.UUID, deque] = {}       # tenant id -> times of its recent requests
_visitors: dict[tuple[uuid.UUID, str], deque] = {}  # (tenant id, IP address) -> times
_busy: dict[uuid.UUID, int] = {}                 # tenant id -> requests being answered now
_plans: dict[str, tuple[float, tuple[int, int]]] = {}  # plan key -> (expiry, limits)


def too_many(retry_after: float) -> HTTPException:
    return HTTPException(429, BUSY, headers={"Retry-After": str(max(1, int(retry_after + 0.999)))})


def plan_limits(plan: str) -> tuple[int, int]:
    """(requests per minute, requests at the same time) of a plan, cached for a minute."""
    now = time.time()
    cached = _plans.get(plan)
    if cached and cached[0] > now:
        return cached[1]
    with get_connection() as conn:
        row = conn.execute("SELECT requests_per_minute, parallel_requests FROM plans WHERE key = %s",
                           (plan,)).fetchone()
    _plans[plan] = (now + PLAN_CACHE_SECONDS, tuple(row) if row else DEFAULT_LIMITS)
    return _plans[plan][1]


def forget_plans() -> None:
    """After a plan's limits were changed in the console."""
    _plans.clear()


def _wait_needed(times: deque | None, limit: int, now: float) -> float:
    """0 when one more request fits in the last minute, else the seconds until one does."""
    if times is None:
        return 0.0
    while times and times[0] <= now - WINDOW_SECONDS:
        times.popleft()
    return 0.0 if len(times) < limit else times[0] + WINDOW_SECONDS - now


def admit(tenant_id: uuid.UUID, visitor: str, per_minute: int) -> None:
    """Count one chat request of the university and the visitor, or raise 429 (not counted)."""
    now = clock()
    with _lock:
        key = (tenant_id, visitor)
        wait = max(_wait_needed(_visitors.get(key), config.VISITOR_REQUESTS_PER_MINUTE, now)
                   if config.VISITOR_REQUESTS_PER_MINUTE > 0 else 0.0,
                   _wait_needed(_universities.get(tenant_id), per_minute, now))
        if wait > 0:
            raise too_many(wait)
        if len(_visitors) >= MAX_VISITORS:
            for old in [k for k, times in _visitors.items() if not times or times[-1] <= now - WINDOW_SECONDS]:
                del _visitors[old]
        _universities.setdefault(tenant_id, deque()).append(now)
        if config.VISITOR_REQUESTS_PER_MINUTE > 0:
            _visitors.setdefault(key, deque()).append(now)


def _take_slot(tenant_id: uuid.UUID, parallel: int) -> bool:
    with _lock:
        if _busy.get(tenant_id, 0) >= parallel:
            return False
        _busy[tenant_id] = _busy.get(tenant_id, 0) + 1
        return True


def _give_back(tenant_id: uuid.UUID) -> None:
    with _lock:
        _busy[tenant_id] -= 1
        if not _busy[tenant_id]:
            del _busy[tenant_id]


async def take_slot(tenant_id: uuid.UUID, parallel: int) -> None:
    """Wait (without holding a thread) for one of the university's slots, or raise 429."""
    deadline = time.monotonic() + config.CHAT_SLOT_WAIT_SECONDS
    while not _take_slot(tenant_id, parallel):
        if time.monotonic() >= deadline:
            raise too_many(SLOT_RETRY_AFTER)
        await asyncio.sleep(SLOT_POLL_SECONDS)


def visitor_of(request: Request) -> str:
    """The visitor's IP address (behind Caddy, Uvicorn's --proxy-headers gives the real one)."""
    return request.client.host if request.client else "unknown"


@asynccontextmanager
async def chat_turn(request: Request):
    """`async with limits.chat_turn(request):` around the work of one chat request."""
    tenant = tenants.current()
    per_minute, parallel = await run_in_threadpool(plan_limits, tenant.plan)
    admit(tenant.id, visitor_of(request), per_minute)
    await take_slot(tenant.id, parallel)
    try:
        yield
    finally:
        _give_back(tenant.id)


def reset() -> None:
    """Forget every counter (tests)."""
    with _lock:
        _universities.clear()
        _visitors.clear()
        _busy.clear()
    _plans.clear()
