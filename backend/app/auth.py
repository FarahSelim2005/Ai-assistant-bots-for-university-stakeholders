"""Logins: email + password per user (the users table, migration 007).

Roles: "tenant_admin" (everything of its university: assistants, documents, branding, users),
"editor" (its university's documents) and "platform_owner" (the platform console, /console).
University users log in on their university's host (the tenant of the request); platform
owners have no university: the console login reads them through platform_owner_login(), as
giu_platform (migration 015), never by the app's role. Sessions and login tickets are
platform tables, also read and written as giu_platform.

Passwords are stored as scrypt hashes (Python's standard library). A login gives a random
token for the "Authorization: Bearer <token>" header. Logins are kept in the database
(sessions, migration 012; only the token's SHA-256 hash is stored) for ADMIN_TOKEN_HOURS, so
a restart or an update does not log anyone out, and a token only works for the university
(or the console) it was issued for.
"""
import hashlib
import hmac
import secrets
import time
import uuid
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException

from app import config, tenants
from app.db import get_platform_connection, get_connection

TENANT_ROLES = ("tenant_admin", "editor")
PLATFORM_OWNER = "platform_owner"
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}


@dataclass(frozen=True)
class Session:
    user_id: uuid.UUID
    email: str
    name: str
    role: str
    tenant_id: uuid.UUID | None  # None: a platform owner
    expiry: float
    token_hash: str = ""  # which login this is (to log out a user's other logins)


def token_hash(token: str) -> str:
    """What the database keeps of a token or ticket: its SHA-256 hash, never the token."""
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------- passwords

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        mine = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), dklen=32, n=int(n), r=int(r), p=int(p))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(mine.hex(), digest)


def password_problem(password: str) -> str | None:
    """Why a new password is not accepted (None: it is fine)."""
    if len(password) < 10:
        return "The password must have at least 10 characters."
    return None


# ---------------------------------------------------------------- logging in

USER_COLUMNS = "id, email, name, role, tenant_id, password_hash, active"


def log_in(email: str, password: str, console: bool = False) -> tuple[str, Session] | None:
    """A token and its session for a correct email and password, else None. University users
    log in on their university's host; platform owners on the console."""
    email = email.strip().lower()
    if console:  # giu_platform reads no password hashes, except platform owners' through this function
        with get_platform_connection() as conn:
            row = conn.execute(f"SELECT {USER_COLUMNS} FROM platform_owner_login(%s)", (email,)).fetchone()
    else:
        tenant_id = tenants.current_id()
        with get_connection(tenant_id) as conn:
            row = conn.execute(f"SELECT {USER_COLUMNS} FROM users WHERE email = %s AND tenant_id = %s",
                               (email, tenant_id)).fetchone()
    if row is None:
        check_password(password, hash_password("not a user"))  # same time as a wrong password
        return None
    user_id, email, name, role, tenant_id, password_hash, active = row
    if not active or not check_password(password, password_hash):
        return None
    with (get_platform_connection() if console else get_connection(tenant_id)) as conn:
        conn.execute("UPDATE users SET last_login_at = now() WHERE id = %s", (user_id,))
    return new_session(user_id, email, name, role, tenant_id)


def store_session(token: str, session: Session) -> Session:
    """Keep a login in the database (also used by the tests to log a user in directly)."""
    with get_platform_connection() as conn:
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, email, name, role, tenant_id, expires_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, to_timestamp(%s)) ON CONFLICT (token_hash) DO UPDATE SET "
            "user_id = EXCLUDED.user_id, email = EXCLUDED.email, name = EXCLUDED.name, role = EXCLUDED.role, "
            "tenant_id = EXCLUDED.tenant_id, expires_at = EXCLUDED.expires_at",
            (token_hash(token), session.user_id, session.email, session.name, session.role, session.tenant_id,
             session.expiry))
    return Session(*[getattr(session, f) for f in ("user_id", "email", "name", "role", "tenant_id", "expiry")],
                   token_hash(token))


def new_session(user_id, email: str, name: str, role: str, tenant_id) -> tuple[str, Session]:
    with get_platform_connection() as conn:  # forget expired logins and tickets
        conn.execute("DELETE FROM sessions WHERE expires_at < now()")
        conn.execute("DELETE FROM login_tickets WHERE expires_at < now()")
    token = secrets.token_urlsafe(32)
    session = Session(user_id, email, name, role, tenant_id, time.time() + config.ADMIN_TOKEN_HOURS * 3600)
    return token, store_session(token, session)


# One-time login links: after the public sign-up, the new admin is logged in on the new
# university's address (another site, so the sign-up page cannot hand over a session). A
# ticket works once, for TICKET_SECONDS, and only on its own university's host.
TICKET_SECONDS = 600


def issue_ticket(user_id: uuid.UUID, tenant_id: uuid.UUID) -> str:
    ticket = secrets.token_urlsafe(32)
    with get_platform_connection() as conn:
        conn.execute("DELETE FROM login_tickets WHERE expires_at < now()")
        conn.execute("INSERT INTO login_tickets (ticket_hash, user_id, tenant_id, expires_at) "
                     "VALUES (%s, %s, %s, now() + %s * interval '1 second')",
                     (token_hash(ticket), user_id, tenant_id, TICKET_SECONDS))
    return ticket


def redeem_ticket(ticket: str) -> tuple[str, Session] | None:
    """A session for a valid ticket of this request's university (the ticket is used up)."""
    with get_platform_connection() as conn:
        found = conn.execute("DELETE FROM login_tickets WHERE ticket_hash = %s "
                             "RETURNING user_id, tenant_id, expires_at > now()", (token_hash(ticket),)).fetchone()
    if found is None or not found[2] or found[1] != tenants.current_id():
        return None
    with get_connection(found[1]) as conn:
        row = conn.execute(f"SELECT {USER_COLUMNS} FROM users WHERE id = %s AND tenant_id = %s",
                           (found[0], found[1])).fetchone()
        if row is None or not row[6]:
            return None
        conn.execute("UPDATE users SET last_login_at = now() WHERE id = %s", (found[0],))
    return new_session(row[0], row[1], row[2], row[3], row[4])


def log_out(token: str) -> None:
    with get_platform_connection() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = %s", (token_hash(token),))


def log_out_user(user_id, keep: Session | None = None) -> None:
    """End every login of this user, except `keep` (the admin making the change)."""
    with get_platform_connection() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = %s AND token_hash <> %s",
                     (user_id, keep.token_hash if keep else ""))


def log_out_university(tenant_id) -> None:
    """End every login of this university's users (it was deleted)."""
    with get_platform_connection() as conn:
        conn.execute("DELETE FROM sessions WHERE tenant_id = %s", (tenant_id,))


def session_of(authorization: str) -> Session | None:
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        return None
    with get_platform_connection() as conn:
        row = conn.execute("SELECT user_id, email, name, role, tenant_id, extract(epoch FROM expires_at) "
                           "FROM sessions WHERE token_hash = %s AND expires_at > now()", (token_hash(token),)).fetchone()
    return Session(*row[:5], float(row[5]), token_hash(token)) if row else None


# ---------------------------------------------------------------- route dependencies

def university_user(authorization: str = Header(default="")) -> Session:
    """A logged-in user of this request's university (any role)."""
    session = session_of(authorization)
    if session is None or session.role not in TENANT_ROLES or session.tenant_id != tenants.current_id():
        raise HTTPException(401, "Please log in again.")
    return session


def tenant_admin(session: Session = Depends(university_user)) -> Session:
    """A tenant_admin of this request's university."""
    if session.role != "tenant_admin":
        raise HTTPException(403, "Only a university admin can do this.")
    return session


def platform_owner(authorization: str = Header(default="")) -> Session:
    """A logged-in platform owner (the console). With APP_ENV=development (your own computer)
    no login is needed: the console opens directly. On a server it always needs one."""
    session = session_of(authorization)
    if session is not None and session.role == PLATFORM_OWNER:
        return session
    if config.is_development():
        return Session(uuid.UUID(int=0), "development", "Development", PLATFORM_OWNER, None, time.time() + 3600)
    raise HTTPException(401, "Please log in again.")
