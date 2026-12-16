"""Fair use of the shared model API keys: limits per university and per visitor.

Every university's chat uses the same model API keys, so one university's heavy traffic must
not slow down the others. Each chat request (a question, a voice question, a file, a CV; not
page loads or admin pages) goes through `chat_turn`:

1. Per visitor: at most config.VISITOR_REQUESTS_PER_MINUTE from one visitor within one
   university in any 60 seconds, so one visitor or bot cannot use up the university's limit.
   A visitor is the chat's browser id (the X-Visitor-Id header, a random id the chat keeps in
   the browser), so students behind one campus Wi-Fi address are counted one by one; a
   request without it is counted by its IP address.
   Per IP address, as a safety net against bots (which can send a new id every time): at most
   config.VISITOR_IP_REQUESTS_PER_MINUTE, much higher, since a whole campus may share one.
2. Per university: at most its plan's requests_per_minute in any 60 seconds (migration 014).
3. Per university: at most its plan's parallel_requests answered at the same time; one more
   waits up to config.CHAT_SLOT_WAIT_SECONDS for a free slot.
Over a limit: HTTP 429 with Retry-After and BUSY, before any model call. A request turned away
by 1 or 2 is not counted. A voice question counts once: its transcription is checked against
the limits and takes a slot, but only the question it becomes (/chat) is counted.

Behind Caddy the visitor's real address comes from X-Forwarded-For (Uvicorn's --proxy-headers):
Caddy ignores the value a client sends and sets the header itself.

The counters live in this process's memory: the backend runs one Uvicorn process (see the
Dockerfile). With several processes or servers they would have to move to a shared store.
"""
import asyncio
import re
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
VISITOR_HEADER = "X-Visitor-Id"
VISITOR_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")

clock = time.monotonic  # replaced in tests to jump a minute ahead

_lock = threading.Lock()
_universities: dict[uuid.UUID, deque] = {}       # tenant id -> times of its recent requests
# (tenant id, "browser", its id) or (tenant id, "ip", address): a visitor; (tenant id, "address",
# address): every request from that address (the safety net) -> times of its recent requests
_visitors: dict[tuple, deque] = {}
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


def admit(tenant_id: uuid.UUID, visitor: tuple[str, str], ip: str, per_minute: int, count: bool = True) -> None:
    """Count one chat request of the university, the visitor and the IP address, or raise 429
    (and count nothing). `visitor`: ("browser", its id) or ("ip", the address). With
    count=False only check (the transcription of a voice question, counted as its question)."""
    now = clock()
    windows = [((tenant_id, *visitor), config.VISITOR_REQUESTS_PER_MINUTE, _visitors),
               ((tenant_id, "address", ip), config.VISITOR_IP_REQUESTS_PER_MINUTE, _visitors),  # every request from it
               (tenant_id, per_minute, _universities)]
    windows = [(key, limit, store) for key, limit, store in windows if limit > 0]
    with _lock:
        wait = max([_wait_needed(store.get(key), limit, now) for key, limit, store in windows], default=0.0)
        if wait > 0:
            raise too_many(wait)
        if not count:
            return
        if len(_visitors) >= MAX_VISITORS:
            for old in [k for k, times in _visitors.items() if not times or times[-1] <= now - WINDOW_SECONDS]:
                del _visitors[old]
        for key, _limit, store in windows:
            store.setdefault(key, deque()).append(now)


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


def ip_of(request: Request) -> str:
    """The visitor's IP address (behind Caddy, Uvicorn's --proxy-headers gives the real one)."""
    return request.client.host if request.client else "unknown"


def visitor_of(request: Request) -> tuple[str, str]:
    """("browser", the chat's browser id) when the request has a valid one, else ("ip", address)."""
    browser = request.headers.get(VISITOR_HEADER, "").strip()
    return ("browser", browser) if VISITOR_ID.match(browser) else ("ip", ip_of(request))


@asynccontextmanager
async def chat_turn(request: Request, count: bool = True):
    """`async with limits.chat_turn(request):` around the work of one chat request.
    count=False: checked and given a slot, but not counted (a voice question's transcription)."""
    tenant = tenants.current()
    per_minute, parallel = await run_in_threadpool(plan_limits, tenant.plan)
    admit(tenant.id, visitor_of(request), ip_of(request), per_minute, count)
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
