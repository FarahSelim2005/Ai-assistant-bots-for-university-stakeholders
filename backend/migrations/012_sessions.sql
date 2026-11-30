-- 012: logins kept in the database instead of the server's memory, so a restart or an
-- update no longer logs everyone out, and several backend servers could share them.
--
-- * sessions: one row per login (admin page, console). Only the SHA-256 hash of the token
--   is stored: someone who reads the table cannot use it to log in.
-- * login_tickets: the one-time links that log a new admin in after the public sign-up.
--
-- Both are read and written with the owner connection only (logins span universities and
-- the console), so giu_app gets no access. Safe to run again.

CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,
    user_id     UUID NOT NULL,
    email       TEXT NOT NULL,
    name        TEXT NOT NULL DEFAULT '',
    role        TEXT NOT NULL,
    tenant_id   UUID,                      -- NULL: a platform owner
    expires_at  TIMESTAMPTZ NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions (user_id);
CREATE INDEX IF NOT EXISTS sessions_tenant ON sessions (tenant_id);

CREATE TABLE IF NOT EXISTS login_tickets (
    ticket_hash TEXT PRIMARY KEY,
    user_id     UUID NOT NULL,
    tenant_id   UUID NOT NULL,
    expires_at  TIMESTAMPTZ NOT NULL
);
