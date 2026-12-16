-- 013: a university's own domain (e.g. chat.auc.edu.eg), added on its admin page (Website).
--
-- * tenant_domains.verified: a host is used (opens the chat, gets an HTTPS certificate) only
--   when verified. Hosts the platform made (<slug>.PLATFORM_DOMAIN, localhost...) are
--   verified; a domain a university adds starts unverified until its DNS points to the server
--   ("Check" on the Website page, app/domains.py).
-- * tenant_domains.custom: added by the university itself, so it may remove it again.
-- * added_at, verified_at: when.
--
-- A host is the table's primary key, so a domain belongs to at most one university.
-- The admin page writes these rows with the owner connection, filtered by its university;
-- giu_app keeps read-only access. Safe to run again.

ALTER TABLE tenant_domains ADD COLUMN IF NOT EXISTS verified BOOLEAN NOT NULL DEFAULT true;
ALTER TABLE tenant_domains ADD COLUMN IF NOT EXISTS custom BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE tenant_domains ADD COLUMN IF NOT EXISTS added_at TIMESTAMPTZ NOT NULL DEFAULT now();
ALTER TABLE tenant_domains ADD COLUMN IF NOT EXISTS verified_at TIMESTAMPTZ;
